import { useMutation, useQuery } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { uiRole, useSession } from '@/auth/session';
import { ErrorBanner } from '@/components/ErrorBanner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { api, friendlyError, isApiError } from '@/lib/api';
import { shortLoc } from '@/lib/format';
import { useAttendanceRules } from '@/lib/rules';
import { shiftName, shiftTimes, withNames } from '@/lib/shift';
import { toast } from '@/lib/toast';
import type { AddGuardAnswer, Employee, Location, Shift } from '@/types/api';
import { useSingleSubmit } from '@/lib/useSingleSubmit';

interface Props {
  open: boolean;
  // Edit this guard. Without it, the sheet adds a new guard.
  guard?: Employee | null;
  // A fixed site (Attendance): the sheet has no site field. `shifts` are its active shifts.
  site?: { id: string; name: string; shifts?: Shift[] };
  // The sites for the site field. Only active sites can get a guard.
  sites?: Location[];
  // The first value of the site field when the sheet adds a guard ('' = no site yet).
  defaultSite?: string;
  // The first usual shift when the sheet adds a guard (an empty shift section, #53). It is used
  // only when it is a shift of the site, and sent only when the "Usual shift" field shows.
  defaultShift?: string;
  onClose: () => void;
  onSaved: () => void;
  // Edit only: the "Disable guard" button. The caller asks for a confirmation.
  onDisable?: (guard: Employee) => void;
}

const FIELD = 'h-12 rounded-xl border-line bg-field px-3.5 text-base';

// Admin only: add a guard, or edit the name, phone and site of a guard.
export function GuardSheet(props: Props) {
  const { open, guard, onClose } = props;
  return (
    <Sheet open={open} onOpenChange={(o) => !o && onClose()}>
      <SheetContent side="bottom" className="mx-auto max-h-[90svh] w-full max-w-[430px] overflow-y-auto rounded-t-3xl">
        {open && <GuardForm key={guard?.id ?? 'new'} {...props} />}
      </SheetContent>
    </Sheet>
  );
}

function GuardForm({
  guard,
  site,
  sites = [],
  defaultSite = '',
  defaultShift = '',
  onClose,
  onSaved,
  onDisable,
}: Props) {
  const editing = !!guard;
  const startSite = site?.id ?? guard?.location_id ?? defaultSite;
  const startShifts = (site ? site.shifts : sites.find((l) => l.id === startSite)?.shifts) || [];
  const start = {
    name: guard?.name ?? '',
    phone: guard?.phone ?? '',
    site: startSite,
    // The usual shift. '' = "No fixed shift", the start value for a new guard.
    shift: guard ? (guard.default_shift_id ?? '') : startShifts.some((x) => x.id === defaultShift) ? defaultShift : '',
  };
  const [values, setValues] = useState(start);
  const changed =
    values.name !== start.name ||
    values.phone !== start.phone ||
    values.site !== start.site ||
    values.shift !== start.shift;
  const moved = editing && values.site !== start.site;
  const choices = sites.filter((l) => l.active || l.id === start.site);
  // "Usual shift" shows only when the rule is on and the chosen site has shifts. A failed load
  // of the rule hides the field; the guard then keeps the usual shift that the server has.
  const rules = useAttendanceRules();
  const siteShifts = (site ? site.shifts : sites.find((l) => l.id === values.site)?.shifts) || [];
  const shiftChoices = withNames(siteShifts)
    .filter((x): x is Shift & { id: string; name: string } => !!x.id)
    .sort((a, b) => a.shift_start.localeCompare(b.shift_start));
  const askShift = !!rules.data?.usual_shift_enabled && shiftChoices.length > 0;
  // Rule off (loaded) and the site has shifts: tell the admin where to turn it on (#54). Plain
  // text, not a link, so the typed values stay. A failed load shows no hint.
  const shiftHint = rules.data?.usual_shift_enabled === false && shiftChoices.length > 0;

  // The staff type of the guard (admin only; it sets the invoice line).
  const admin = uiRole(useSession()) === 'admin';
  const types = useQuery({
    queryKey: ['staff-types'],
    enabled: admin && !!guard,
    queryFn: () =>
      api<{
        staff_types: { id: string; name: string; active: boolean; is_default: boolean }[];
        employee_types: Record<string, string>;
      }>('/api/billing/staff-types'),
  });
  const typeChoices = (types.data?.staff_types ?? []).filter((t) => t.active);
  const typeStart = guard ? (types.data?.employee_types[guard.id] ?? '') : '';
  const [typeId, setTypeId] = useState<string | null>(null);
  const typeShown = typeId ?? typeStart;
  const typeChanged = typeId !== null && typeId !== typeStart;

  const once = useSingleSubmit({ closesOnSuccess: true });
  const save = useMutation({
    mutationFn: () =>
      api<AddGuardAnswer>(guard ? `/api/employees/${encodeURIComponent(guard.id)}` : '/api/employees', {
        method: guard ? 'PATCH' : 'POST',
        body: JSON.stringify({
          name: values.name.trim(),
          phone: values.phone.trim(),
          location_id: values.site || null,
          ...(askShift ? { default_shift_id: values.shift || null } : {}),
        }),
      }),
    onSuccess: async (r) => {
      if (guard && typeChanged)
        await api(`/api/billing/employees/${encodeURIComponent(guard.id)}/type`, {
          method: 'PUT',
          body: JSON.stringify({ staff_type_id: typeId || null }),
        });
      toast(r.warning || `${editing ? 'Guard saved' : 'Guard added'} · ${values.name.trim()}`);
      onSaved();
      onClose();
    },
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!editing || changed || typeChanged) once(() => save.mutateAsync());
  };
  const error = save.error && friendlyError(isApiError(save.error) ? save.error.status : 0, save.error.message);
  const set = (k: keyof typeof values) => (v: string) =>
    // A new site clears the usual shift: the shifts belong to a site.
    setValues((old) => ({ ...old, [k]: v, ...(k === 'site' && v !== old.site ? { shift: '' } : {}) }));

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-3.5 px-5 pb-6">
      <SheetHeader className="px-0 pt-5 pb-0">
        <SheetTitle className="text-lg font-bold text-text">{guard ? `Edit ${guard.name}` : 'Add a guard'}</SheetTitle>
        <SheetDescription className="text-sm text-muted-foreground">
          {guard ? `Guard ID ${guard.id}.` : site ? `The guard joins ${site.name}.` : 'The app gives the guard ID.'}
        </SheetDescription>
      </SheetHeader>
      <fieldset disabled={save.isPending} className="flex flex-col gap-3">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="ag-name">Name</Label>
          <Input
            id="ag-name"
            required
            minLength={2}
            maxLength={80}
            autoComplete="off"
            value={values.name}
            onChange={(e) => set('name')(e.target.value)}
            className={FIELD}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="ag-phone">Phone</Label>
          <Input
            id="ag-phone"
            type="tel"
            required
            minLength={7}
            maxLength={25}
            pattern="[0-9+\(\) \-]+"
            title="Use digits, spaces, +, - and brackets."
            inputMode="tel"
            value={values.phone}
            onChange={(e) => set('phone')(e.target.value)}
            className={FIELD}
          />
        </div>
        {!site && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="ag-site">Site</Label>
            <select
              id="ag-site"
              value={values.site}
              onChange={(e) => set('site')(e.target.value)}
              aria-describedby={moved ? 'ag-site-note' : undefined}
              className={`${FIELD} w-full border hover:border-blue/40 focus-visible:outline-2 focus-visible:outline-blue`}
            >
              <option value="">No site yet</option>
              {choices.map((l) => (
                <option key={l.id} value={l.id}>
                  {shortLoc(l.name)}
                </option>
              ))}
            </select>
            {moved && (
              <small id="ag-site-note" className="text-[13px] text-muted-foreground">
                The attendance history stays at the old site.
              </small>
            )}
          </div>
        )}
        {shiftHint && (
          <p className="text-[13px] text-muted-foreground">
            {'To choose a usual shift, turn on "Usual shift for guards" in Settings › Attendance rules.'}
          </p>
        )}
        {askShift && (
          <div role="group" aria-labelledby="ag-shift-label" className="flex flex-col gap-1.5">
            <span id="ag-shift-label" className="text-sm font-medium">
              Usual shift <span className="font-normal text-muted-foreground">(optional)</span>
            </span>
            <RadioGroup
              aria-labelledby="ag-shift-label"
              value={values.shift || 'none'}
              onValueChange={(v) => set('shift')(v === 'none' ? '' : v)}
              className="gap-2"
            >
              {[
                ...shiftChoices.map((x) => ({
                  id: x.id,
                  name: shiftName(x),
                  times: shiftTimes(x),
                })),
                { id: 'none', name: 'No fixed shift', times: '' },
              ].map((o) => (
                <label
                  key={o.id}
                  htmlFor={`ag-shift-${o.id}`}
                  className="tap-card flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border bg-card px-3.5 py-2 has-[[data-state=checked]]:border-blue has-[[data-state=checked]]:bg-blue-tint"
                >
                  <RadioGroupItem id={`ag-shift-${o.id}`} value={o.id} />
                  <span className="flex-1 text-[15px] font-semibold">{o.name}</span>
                  {o.times && <span className="text-[13px] text-muted-foreground">{o.times}</span>}
                </label>
              ))}
            </RadioGroup>
            <small className="text-[13px] text-muted-foreground">The guard can still check in to any shift.</small>
          </div>
        )}
      </fieldset>
      {guard && admin && typeChoices.length > 0 && (
        <label className="flex flex-col gap-1.5 text-sm font-medium">
          Staff type
          <select
            className="h-12 rounded-lg border bg-card px-3 text-base font-normal"
            value={typeShown}
            onChange={(e) => setTypeId(e.target.value)}
          >
            <option value="">Default type</option>
            {typeChoices.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <ErrorBanner message={error} />
      <div className="mt-1 grid grid-cols-2 gap-2">
        <Button type="button" variant="outline" className="h-12" disabled={save.isPending} onClick={onClose}>
          Cancel
        </Button>
        <Button
          type="submit"
          className="h-12"
          disabled={save.isPending || (editing && !changed && !typeChanged)}
          aria-busy={save.isPending || undefined}
        >
          {save.isPending ? 'Saving…' : editing ? 'Save' : 'Add guard'}
        </Button>
      </div>
      {guard && onDisable && (
        <Button
          type="button"
          variant="outline"
          className="h-12 text-red-text"
          disabled={save.isPending}
          onClick={() => onDisable(guard)}
        >
          Disable guard
        </Button>
      )}
    </form>
  );
}
