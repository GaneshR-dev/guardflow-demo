import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, MapPin, Search, UserPlus } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { uiRole, useSession } from '@/auth/session';
import { EmptyState } from '@/components/EmptyState';
import { ErrorBanner } from '@/components/ErrorBanner';
import { LoadingRows } from '@/components/LoadingRows';
import { GuardSheet } from '@/components/GuardSheet';
import { LocationSheet } from '@/components/LocationSheet';
import { ScreenError } from '@/components/ScreenError';
import { ShiftAlertBar } from '@/components/ShiftAlertBar';
import { StickySearchBar } from '@/components/StickySearchBar';
import { Button } from '@/components/ui/button';
import { Page } from '@/layout/AppShell';
import { api, ApiError, friendlyError, isApiError } from '@/lib/api';
import { fmtShortDay, fmtTime, istNow, shortLoc, todayISO } from '@/lib/format';
import { actualText } from '@/lib/shift';
import { oneRowEach, openRecord } from '@/lib/hours';
import { useScrolledPast } from '@/lib/useScrolledPast';
import type { AttendanceAnswer, AttendanceRecord, Location, LookupMatch } from '@/types/api';
import { EditButton, GuardCard, GuardList, RowButton } from './attendance/AttendanceRow';
import { CompactFilters } from './attendance/CompactFilters';
import { EditTimesSheet } from './attendance/EditTimesSheet';
import { statusOf } from './attendance/status';
import { filterRows, matchesSearch, type StatusFilter } from './attendance/filters';
import { StatusTiles } from './attendance/StatusTiles';
import { useAttendanceActions } from './attendance/useAttendanceActions';
import { filterItems, minutesInto, nthShiftTag, shiftSections, type SectionItem } from './attendance/shiftGroups';
import { ShiftSections } from './attendance/ShiftSections';

const FILTERS: StatusFilter[] = ['all', 'not_in', 'checked_in', 'completed'];

const EMPTY: Record<StatusFilter, string> = {
  all: 'No guards at this site yet.',
  not_in: 'All guards are checked in.',
  checked_in: 'No guards are checked in.',
  completed: 'No guards checked out yet.',
};

function useDebounced<T>(value: T, ms: number) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

// The IST wall clock, new each minute, so the running shift changes on time.
function useNow() {
  const [now, setNow] = useState(istNow);
  useEffect(() => {
    const t = setInterval(() => setNow(istNow()), 60_000);
    return () => clearInterval(t);
  }, []);
  return now;
}

// Search for guards at other sites. A 404 means "no match", not an error.
async function lookup(q: string): Promise<LookupMatch[]> {
  try {
    const r = await api<LookupMatch | { matches: LookupMatch[] }>(
      '/api/employee-lookup?employee_id=' + encodeURIComponent(q),
    );
    return 'matches' in r ? r.matches : [r];
  } catch (err) {
    if (isApiError(err) && err.status === 404) return [];
    throw err;
  }
}

export function Attendance() {
  const session = useSession();
  const admin = uiRole(session) === 'admin';
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const status = (FILTERS as string[]).includes(params.get('status') || '')
    ? (params.get('status') as StatusFilter)
    : 'all';
  const [text, setText] = useState(params.get('q') || '');
  const q = useDebounced(text.trim(), 300);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  // The usual shift that "Add guards" in an empty shift section gives the guard sheet (#53).
  const [addShift, setAddShift] = useState('');
  const [editing, setEditing] = useState<AttendanceRecord | null>(null);
  const [blocked, setBlocked] = useState<unknown>(null);
  // The shift lists that the user folded or opened, by shift ID. A new load keeps them.
  const [folds, setFolds] = useState<Record<string, boolean>>({});
  const now = useNow();

  const setParam = (key: string, value: string) =>
    setParams(
      (p) => {
        const next = new URLSearchParams(p);
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );
  // Keep the search in the URL, so a reload keeps it.
  const paramsRef = useRef(params);
  useEffect(() => {
    paramsRef.current = params;
  }, [params]);
  useEffect(() => {
    // Do nothing when the URL already has this search, so the update cannot repeat.
    if ((paramsRef.current.get('q') || '') === q) return;
    setParams(
      (p) => {
        const next = new URLSearchParams(p);
        if (q) next.set('q', q);
        else next.delete('q');
        return next;
      },
      { replace: true },
    );
  }, [q, setParams]);

  const sites = useQuery({ queryKey: ['locations'], queryFn: () => api<Location[]>('/api/locations') });
  const active = (sites.data || []).filter((l) => l.active);
  const wanted = params.get('location');
  const site = wanted ? active.find((l) => l.id === wanted) || null : active[0] || null;

  // `by_shift=1`: one row for each record (a guard with two shifts has two rows), with the shift.
  // Load each site one time. The filters and the search work on the phone, with no new request.
  // The data is fresh for 30 seconds; after that, coming back to the app loads it again (other
  // supervisors can mark attendance at the same time). Each action loads it again too.
  const list = useQuery({
    queryKey: ['attendance', site?.id],
    enabled: !!site,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
    queryFn: () =>
      api<AttendanceAnswer>(
        '/api/attendance?' + new URLSearchParams({ location_id: site!.id, day: todayISO(), by_shift: '1' }),
      ),
  });
  // The list filters at once on each key. The URL and the search at other sites wait 300 ms.
  const find = text.trim();
  const others = useQuery({ queryKey: ['lookup', q], enabled: !!site && q.length >= 2, queryFn: () => lookup(q) });

  const { askCheckin, askCheckout, dialog } = useAttendanceActions(site, setBlocked);
  const setStatus = (v: StatusFilter) => setParam('status', v === 'all' ? '' : v);

  // Show the compact filters in the sticky bar when the big tiles are above the screen.
  const [tilesRef, compact] = useScrolledPast<HTMLDivElement>();
  const changeSite = (id: string) => {
    setBlocked(null);
    setSheetOpen(false);
    setParam('location', id);
  };

  const siteControl =
    site && active.length > 1 ? (
      <button
        type="button"
        aria-haspopup="dialog"
        aria-label={`Change site, now ${shortLoc(site.name)}`}
        onClick={() => setSheetOpen(true)}
        className="tap-card flex h-11 max-w-[60%] items-center gap-2 rounded-xl border bg-card px-3 text-[15px] font-semibold text-text focus-visible:outline-2 focus-visible:outline-blue"
      >
        <MapPin className="size-[18px] shrink-0 text-blue" aria-hidden="true" />
        <span className="truncate">{shortLoc(site.name)}</span>
        <ChevronDown className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      </button>
    ) : site ? (
      <span className="flex h-11 items-center gap-2 text-[15px] font-semibold">
        <MapPin className="size-[18px] text-blue" aria-hidden="true" />
        {shortLoc(site.name)}
      </span>
    ) : null;

  let body;
  if (sites.isPending) body = <LoadingRows label="Loading your sites…" rows={4} />;
  else if (sites.error && !sites.data)
    body = <ScreenError error={sites.error} what="your sites" onRetry={() => sites.refetch()} />;
  else if (!active.length)
    body = admin ? (
      <EmptyState icon={<MapPin />} title="No sites yet" text="Add a site to start marking attendance.">
        <Button asChild className="h-12 px-[22px]">
          <Link to="/locations?add=1">Add a site</Link>
        </Button>
      </EmptyState>
    ) : (
      <EmptyState
        icon={<MapPin />}
        title="No sites yet"
        text="You have no site. Ask an admin to give you access to a site."
      />
    );
  else if (!site)
    body = (
      <ScreenError error={new ApiError('Site not found', 404)} atLocation onChooseLocation={() => setSheetOpen(true)} />
    );
  else if (blocked)
    body = (
      <ScreenError
        error={blocked}
        atLocation
        onChooseLocation={() => setSheetOpen(true)}
        onRetry={() => {
          setBlocked(null);
          list.refetch();
        }}
      />
    );
  else {
    const data = list.data;
    const siteRows = data ? oneRowEach(data.rows) : [];
    const rows = filterRows(siteRows, status, find);
    // A site with shifts shows one list for each shift. An older server sends no `shifts`.
    const shifts = data?.shifts;
    const usualShift = !!data?.usual_shift_enabled;
    const sections =
      data && shifts?.length
        ? shiftSections({ rows: data.rows, shifts, usualShift, now: minutesInto(data.day, now) })
        : null;
    // With no filter and no search, the shift sections show also when all are empty: each empty
    // shift then shows "No guards in this shift yet." (#53).
    const hasMatch = (status === 'all' && !find) || !!sections?.some((x) => filterItems(x.items, status, find).length);
    // The guards with an open check-in today. A checked-out card of such a guard has no "Check in".
    const atWork = new Set((data?.rows || []).filter((r) => r.status === 'checked_in').map((r) => r.employee_id));
    const stale = (data?.stale_open || []).filter(
      (r) => (status === 'all' || status === 'checked_in') && matchesSearch(r, find),
    );
    const matches = (others.data || []).filter(
      (m) => m.location_id !== site.id && !siteRows.some((r) => r.employee_id === m.id),
    );
    const editFor = (r: AttendanceRecord) =>
      admin && r.status !== 'not_in' ? <EditButton name={r.name} onClick={() => setEditing(r)} /> : undefined;
    const actionFor = (r: AttendanceRecord) =>
      r.status === 'checked_in' ? (
        <RowButton
          outline
          guard={r.name}
          onClick={() => {
            const open = openRecord(r.employee_id, data!.rows, data!.stale_open);
            askCheckout({ id: r.employee_id, name: r.name }, open?.check_in ?? r.check_in);
          }}
        >
          Check out
        </RowButton>
      ) : (
        // Not checked in, or checked out: a checked-out guard can start one more shift. The same filled
        // button as the other check-ins (the server asks to confirm a second shift).
        <RowButton guard={r.name} onClick={() => askCheckin({ id: r.employee_id, name: r.name }, !!r.adhoc)}>
          Check in
        </RowButton>
      );
    const sectionCard = ({ row: r, upcoming, nth }: SectionItem) => (
      <GuardCard
        key={(r.id ?? 'none') + r.employee_id}
        name={r.name}
        id={r.employee_id}
        adhoc={r.adhoc}
        tag={nthShiftTag(nth)}
        late={r.arrival === 'late'}
        note={actualText(r)}
        status={
          upcoming
            ? {
                // The header already shows the start time.
                text: 'Not started',
                tone: 'text-muted-foreground',
                hollow: true,
              }
            : statusOf(r)
        }
        edit={editFor(r)}
        action={
          r.status === 'completed' && atWork.has(r.employee_id) ? undefined : upcoming ? (
            <RowButton
              outline
              guard={r.name}
              onClick={() => askCheckin({ id: r.employee_id, name: r.name }, !!r.adhoc)}
            >
              Check in
            </RowButton>
          ) : (
            actionFor(r)
          )
        }
      />
    );
    body = (
      <>
        <StatusTiles ref={tilesRef} value={status} counts={data?.summary} disabled={!data} onChange={setStatus} />

        {/* The search stays at the top while the list scrolls. When the big tiles scroll out of view,
            a one-line copy of the filters shows here too. */}
        <StickySearchBar
          value={text}
          onChange={setText}
          label="Search guards by name or guard ID"
          placeholder="Search name or guard ID"
          stuck={compact}
        >
          {compact && data && <CompactFilters value={status} counts={data.summary} onChange={setStatus} />}
        </StickySearchBar>

        {list.error && data && (
          <ErrorBanner
            message={`Could not refresh. ${friendlyError(isApiError(list.error) ? list.error.status : 0, list.error.message)}`}
          />
        )}

        {list.isPending ? (
          <div className="mt-2">
            <LoadingRows label={`Loading attendance at ${shortLoc(site.name)}…`} rows={6} />
          </div>
        ) : !data ? (
          <ScreenError
            error={list.error}
            atLocation
            plain
            what="the attendance"
            onRetry={() => list.refetch()}
            onChooseLocation={() => setSheetOpen(true)}
          />
        ) : (
          <>
            {stale.length > 0 && (
              <section aria-label="Missed check-out" className="mt-3">
                <h2 className="mb-2.5 text-base font-bold">Missed check-out</h2>
                <GuardList>
                  {stale.map((r) => (
                    <GuardCard
                      key={r.employee_id + r.day}
                      name={r.name}
                      id={r.employee_id}
                      status={{ text: `Since ${fmtShortDay(r.day)}, ${fmtTime(r.check_in)}`, tone: 'text-amber-text' }}
                      action={
                        <RowButton
                          outline
                          guard={r.name}
                          onClick={() =>
                            askCheckout({ id: r.employee_id, name: r.name }, r.check_in, fmtShortDay(r.day))
                          }
                        >
                          Check out
                        </RowButton>
                      }
                    />
                  ))}
                </GuardList>
              </section>
            )}

            {!!data?.missed_checkouts?.length && (
              <p
                role="alert"
                className="mt-3 rounded-2xl border border-amber/40 bg-card px-4 py-3 text-sm"
                data-testid="missed-checkouts"
              >
                <strong>Missed check-out</strong> for {data.missed_checkouts.map((m) => m.name).join(', ')}. Check{' '}
                {data.missed_checkouts.length === 1 ? 'this guard' : 'these guards'} out before a new check-in.
              </p>
            )}

            <ShiftAlertBar siteId={site.id} />

            {shifts && !shifts.length && (
              <p className="mt-3 flex min-h-11 flex-wrap items-center gap-x-2 rounded-2xl border bg-card px-4 py-2 text-sm text-muted-foreground">
                No shifts at this site yet.
                {admin && (
                  <Link
                    to={`/locations/${encodeURIComponent(site.id)}?shifts=1`}
                    className="tap-icon -my-1 inline-flex h-11 items-center rounded-lg px-1 font-semibold text-blue"
                  >
                    Add shifts
                  </Link>
                )}
              </p>
            )}

            {sections && hasMatch ? (
              <ShiftSections
                sections={sections}
                usualShift={usualShift}
                status={status}
                find={find}
                folds={folds}
                onFold={(k, open) => setFolds((f) => ({ ...f, [k]: open }))}
                card={sectionCard}
                onAddGuards={
                  admin
                    ? (shiftId) => {
                        setAddShift(shiftId);
                        setAddOpen(true);
                      }
                    : undefined
                }
              />
            ) : (
              <section aria-label="Guards at this site" className="mt-3">
                {stale.length > 0 && rows.length > 0 && <h2 className="mb-2.5 text-base font-bold">Today</h2>}
                {rows.length && !sections ? (
                  <GuardList>
                    {rows.map((r) => (
                      <GuardCard
                        key={r.employee_id}
                        name={r.name}
                        id={r.employee_id}
                        adhoc={r.adhoc}
                        status={statusOf(r)}
                        late={r.arrival === 'late'}
                        edit={editFor(r)}
                        action={actionFor(r)}
                      />
                    ))}
                  </GuardList>
                ) : find ? (
                  <EmptyState icon={<Search />} title={`No guards match "${find}"`} text="Check the name or guard ID.">
                    {/* Simple text and a link, not a box (the collaborator's choice). */}
                    <p className="text-[13px] text-muted-foreground">
                      Can't find a guard?{' '}
                      {admin ? `Add a new guard to ${shortLoc(site.name)}.` : 'Ask an admin to add the guard.'}
                    </p>
                    {admin && (
                      <Button variant="link" className="h-11 gap-1.5 px-0 text-blue" onClick={() => setAddOpen(true)}>
                        <UserPlus className="size-[18px]" aria-hidden="true" />
                        Add a guard
                      </Button>
                    )}
                  </EmptyState>
                ) : (
                  <EmptyState
                    icon={<Search />}
                    title={EMPTY[status]}
                    text={
                      status === 'all'
                        ? 'Guards that join this site show here.'
                        : 'Show all guards to see the full list.'
                    }
                  >
                    {status !== 'all' && (
                      <Button variant="outline" className="h-12 px-[22px]" onClick={() => setStatus('all')}>
                        Show all
                      </Button>
                    )}
                  </EmptyState>
                )}
              </section>
            )}

            {/* Show this section only when another site has a match, or the search failed. */}
            {q.length >= 2 && (matches.length > 0 || others.isError) ? (
              <section aria-label={`Other guards matching "${q}"`} className="mt-5">
                <h2 className="mb-2.5 text-base font-bold">Other guards matching “{q}”</h2>
                {others.isError ? (
                  <ErrorBanner message="Could not search the other sites. Try again in a moment." />
                ) : (
                  <GuardList>
                    {matches.map((m) => (
                      <GuardCard
                        key={m.id}
                        name={m.name}
                        id={m.id}
                        meta={m.location_name ? shortLoc(m.location_name) : 'No site'}
                        faded={!m.active}
                        adhoc={!!m.active}
                        status={
                          m.active
                            ? undefined
                            : { text: 'Disabled. An admin can enable this guard.', tone: 'text-muted-foreground' }
                        }
                        action={
                          m.active ? (
                            <RowButton guard={m.name} onClick={() => askCheckin({ id: m.id, name: m.name }, true)}>
                              Check in
                            </RowButton>
                          ) : undefined
                        }
                      />
                    ))}
                  </GuardList>
                )}
              </section>
            ) : null}
          </>
        )}
      </>
    );
  }

  const addButton =
    admin && site ? (
      <Button
        variant="ghost"
        size="icon"
        className="size-11 text-blue"
        aria-label="Add a guard"
        onClick={() => setAddOpen(true)}
      >
        <UserPlus className="size-[22px]" aria-hidden="true" />
      </Button>
    ) : undefined;

  return (
    <Page
      title="Mark attendance"
      action={addButton}
      context={
        <>
          {siteControl ?? <span />}
          <span className="text-sm text-muted-foreground">
            {list.data ? fmtShortDay(list.data.day) : ''} · Times in IST
          </span>
        </>
      }
    >
      {body}
      {dialog}
      <LocationSheet
        open={sheetOpen}
        onOpenChange={setSheetOpen}
        locations={active}
        current={site?.id || ''}
        onPick={changeSite}
      />
      {site && admin && (
        <>
          <EditTimesSheet
            record={editing}
            site={site}
            day={list.data?.day || ''}
            checkoutBuffer={list.data?.checkout_buffer_minutes}
            onClose={() => setEditing(null)}
            onSaved={() => queryClient.invalidateQueries({ queryKey: ['attendance'] })}
          />
          <GuardSheet
            open={addOpen}
            site={{ id: site.id, name: shortLoc(site.name), shifts: list.data?.shifts ?? site.shifts }}
            defaultShift={addShift}
            onClose={() => {
              setAddOpen(false);
              setAddShift('');
            }}
            onSaved={() => {
              queryClient.invalidateQueries({ queryKey: ['employees'] });
              queryClient.invalidateQueries({ queryKey: ['attendance'] });
              queryClient.invalidateQueries({ queryKey: ['locations'] });
              queryClient.invalidateQueries({ queryKey: ['dashboard'] });
            }}
          />
        </>
      )}
    </Page>
  );
}
