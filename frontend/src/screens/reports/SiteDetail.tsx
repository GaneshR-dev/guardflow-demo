import { useQuery } from '@tanstack/react-query';
import { BarChart3, ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router';
import { EmptyState } from '@/components/EmptyState';
import { ErrorBanner } from '@/components/ErrorBanner';
import { LoadingRows } from '@/components/LoadingRows';
import { ScreenError } from '@/components/ScreenError';
import { Page } from '@/layout/AppShell';
import { api, friendlyError, isApiError } from '@/lib/api';
import { fmtMonth, fmtShortDay, locationShifts, locCity, plural, shortLoc, todayISO } from '@/lib/format';
import { shiftTimes } from '@/lib/shift';
import { cn } from '@/lib/utils';
import type { DayShift, Location, MonthSummary } from '@/types/api';
import { thisMonth, useExcel, useMonthReport } from './data';
import { ExcelButton } from './ExcelButton';
import { SummaryCard } from './SummaryCard';

// The days that show before "Show N more days".
const FIRST_DAYS = 7;

type Day = MonthSummary['days'][number];

// The result of a day at a glance.
function dayResult(x: Day) {
  if (x.not_in) return { text: `${x.not_in} not checked in`, tone: 'bg-amber-soft text-amber-text' };
  if (x.checked_in) return { text: `${x.checked_in} checked in`, tone: 'bg-green-soft text-green-text' };
  return { text: 'All checked out', tone: 'bg-green-soft text-green-text' };
}

// One shift on a day card. With the usual shift on, the server knows who to expect: "8 of 10"
// and a bar (green = came, amber = did not come). Else only "10 checked out".
function ShiftLine({ s }: { s: DayShift }) {
  const came = s.completed + s.checked_in;
  const name = s.label?.trim() || (s.shift_start ? shiftTimes(s) : 'No shift');
  const times = s.label?.trim() && s.shift_start ? shiftTimes(s) : '';
  const expected = s.expected ?? 0;
  return (
    <span className="flex items-center gap-3">
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="text-sm font-semibold">{name}</span>
        {times && <span className="text-[13px] text-muted-foreground">{times}</span>}
      </span>
      {expected > 0 ? (
        <span className="flex w-24 shrink-0 flex-col items-end gap-1">
          <span className="text-sm font-semibold tabular-nums">
            {came} of {expected}
          </span>
          <span aria-hidden="true" className="flex h-1.5 w-full overflow-hidden rounded-full bg-amber-soft">
            <span className="block h-full bg-green" style={{ width: `${Math.min(100, (came * 100) / expected)}%` }} />
            {came < expected && <span className="block h-full flex-1 bg-amber" />}
          </span>
        </span>
      ) : (
        <span className="shrink-0 text-right text-[13px] font-semibold text-muted-foreground">
          {s.completed} checked out
          {s.checked_in ? <span className="block text-green-text">{s.checked_in} checked in</span> : null}
        </span>
      )}
    </span>
  );
}

// One site for one month: the summary and one row for each day. A day opens the Day tab.
export function SiteDetail() {
  const { id = '' } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const month = params.get('month') || thisMonth();
  const sites = useQuery({ queryKey: ['locations'], queryFn: () => api<Location[]>('/api/locations') });
  const site = sites.data?.find((l) => l.id === id);
  const report = useMonthReport(month, id, true);
  const excel = useExcel();
  const assigned = site?.assigned_count || 0;
  const city = locCity(site?.name);
  const today = todayISO();
  const d = report.data;
  const [allDays, setAllDays] = useState(false);
  const shiftCount = site ? locationShifts(site).length : 0;

  let body;
  if (report.isPending) body = <LoadingRows label="Loading the days…" rows={7} />;
  else if (!d)
    body = <ScreenError error={report.error} atLocation plain what="the report" onRetry={() => report.refetch()} />;
  else if (!d.totals.records)
    body = (
      <EmptyState
        icon={<BarChart3 />}
        title="No attendance this month"
        text="Records show here when guards check in."
      />
    );
  else
    body = (
      <>
        <SummaryCard t={d.totals} />
        <h2 className="mt-6 mb-2.5 text-base font-bold">By day</h2>
        <ul className="flex flex-col gap-2.5">
          {(allDays ? d.days : d.days.slice(0, FIRST_DAYS)).map((x) => {
            const go = () => navigate(`/reports?date=${x.day}&site=${encodeURIComponent(id)}`);
            // A server with shifts sends `shifts` for each day: one line for each shift.
            if (x.shifts) {
              const result = dayResult(x);
              return (
                <li key={x.day}>
                  <button
                    type="button"
                    onClick={go}
                    className="tap-card flex w-full flex-col gap-3 rounded-2xl border bg-card px-4 py-3 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue"
                  >
                    <span className="flex w-full items-center gap-2">
                      <strong className="flex-1 text-[15px]">{fmtShortDay(x.day)}</strong>
                      {x.day === today && (
                        <span className="rounded-full bg-soft px-2 py-0.5 text-xs font-semibold text-muted-foreground">
                          Today
                        </span>
                      )}
                      <span className={cn('rounded-full px-2 py-0.5 text-xs font-semibold', result.tone)}>
                        {result.text}
                      </span>
                    </span>
                    {x.shifts.length > 0 && (
                      <span className="flex w-full flex-col gap-2.5">
                        {x.shifts.map((s) => (
                          <ShiftLine key={s.shift_id ?? 'none'} s={s} />
                        ))}
                      </span>
                    )}
                  </button>
                </li>
              );
            }
            const dt = new Date(x.day + 'T00:00:00');
            const present = x.completed + x.checked_in;
            const open = x.checked_in || x.not_in;
            const missing = assigned - x.records;
            const sub = open
              ? `${x.completed} checked out · ${x.checked_in} checked in · ${x.not_in} not checked in`
              : `All shifts completed${missing > 0 ? ` · ${missing} no record` : ''}`;
            return (
              <li key={x.day}>
                <button
                  type="button"
                  onClick={go}
                  className="tap-card flex w-full items-center gap-3 rounded-2xl border bg-card px-4 py-3 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue"
                >
                  <span className="flex w-10 shrink-0 flex-col items-center leading-tight">
                    <strong className="text-lg">{dt.getDate()}</strong>{' '}
                    <small className="text-xs text-muted-foreground">
                      {new Intl.DateTimeFormat('en-GB', { weekday: 'short' }).format(dt)}
                    </small>
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <strong className="text-[15px]">
                      {present} of {assigned || x.records} present
                    </strong>
                    <small className="text-[13px] text-muted-foreground">{sub}</small>
                  </span>
                  {x.day === today && (
                    <span className="rounded-full bg-amber-soft px-2 py-0.5 text-xs font-semibold text-amber-text">
                      Today
                    </span>
                  )}
                  <ChevronRight className="size-[18px] shrink-0 text-muted-foreground" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
        {d.days.length > FIRST_DAYS && (
          <button
            type="button"
            aria-expanded={allDays}
            onClick={() => setAllDays((v) => !v)}
            className="tap-icon mt-2 h-11 w-full rounded-xl text-sm font-semibold text-blue focus-visible:outline-2 focus-visible:outline-blue"
          >
            {allDays ? 'Show less' : `Show ${plural(d.days.length - FIRST_DAYS, 'more day', 'more days')}`}
          </button>
        )}
      </>
    );

  return (
    <Page
      title={site ? shortLoc(site.name) : 'Site'}
      back={{ to: `/reports?tab=month&month=${month}`, label: 'Reports' }}
      action={
        <ExcelButton
          disabled={!d?.totals.records}
          busy={excel.isPending}
          onClick={() => excel.mutate({ month, site: id })}
        />
      }
      context={
        <p className="text-sm text-muted-foreground">
          {(city ? city + ' · ' : '') +
            plural(assigned, 'guard') +
            (shiftCount > 1 ? ' · ' + plural(shiftCount, 'shift') : '') +
            ' · ' +
            fmtMonth(new Date(month + '-01T00:00:00'))}
        </p>
      }
    >
      {excel.error && (
        <ErrorBanner
          message={`Could not download the Excel file. ${friendlyError(isApiError(excel.error) ? excel.error.status : 0, excel.error.message)}`}
        />
      )}
      {body}
    </Page>
  );
}
