import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { uiRole, useSession } from '@/auth/session';
import { ErrorBanner } from '@/components/ErrorBanner';
import { LoadingRows } from '@/components/LoadingRows';
import { ScreenError } from '@/components/ScreenError';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Page } from '@/layout/AppShell';
import { api, friendlyError, isApiError } from '@/lib/api';
import { shortLoc } from '@/lib/format';
import { toast } from '@/lib/toast';
import { useBilling, type CompanyBilling, type SiteBilling } from './billing-data';

const errorText = (e: unknown) =>
  e ? friendlyError(isApiError(e) ? e.status : 0, e instanceof Error ? e.message : '') : null;

function Gate({
  title,
  children,
}: {
  title: string;
  children: (data: NonNullable<ReturnType<typeof useBilling>['data']>) => React.ReactNode;
}) {
  const admin = uiRole(useSession()) === 'admin';
  const billing = useBilling();
  let body;
  if (!admin) body = <p className="text-sm text-muted-foreground">Only an admin can open this screen.</p>;
  else if (billing.isPending) body = <LoadingRows label="Loading…" rows={3} />;
  else if (!billing.data)
    body = <ScreenError error={billing.error} plain what={title.toLowerCase()} onRetry={() => billing.refetch()} />;
  else body = children(billing.data);
  return (
    <Page title={title} back={{ to: '/settings', label: 'Settings' }}>
      {body}
    </Page>
  );
}

function Field({
  label,
  value,
  onChange,
  hint,
  inputMode,
  maxLength,
  type,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  hint?: string;
  inputMode?: 'numeric' | 'decimal' | 'text';
  maxLength?: number;
  type?: string;
}) {
  return (
    <label className="block px-4 py-3 text-sm">
      <strong className="block text-base">{label}</strong>
      {hint && <small className="block text-[13px] text-muted-foreground">{hint}</small>}
      <Input
        className="mt-1.5 h-11"
        value={value}
        type={type}
        inputMode={inputMode}
        maxLength={maxLength}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

// The company tax and bank details. They print on each invoice.
export function CompanyDetails() {
  return <Gate title="Company details">{(d) => <CompanyForm initial={d.company} />}</Gate>;
}

function CompanyForm({ initial }: { initial: CompanyBilling }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState(initial);
  const set = (patch: Partial<CompanyBilling>) => setForm((f) => ({ ...f, ...patch }));
  const save = useMutation({
    mutationFn: () => api('/api/billing/company', { method: 'PUT', body: JSON.stringify(form) }),
    onSuccess: () => {
      toast('Saved');
      queryClient.invalidateQueries({ queryKey: ['billing'] });
    },
  });
  return (
    <>
      <p className="mb-3 text-sm text-muted-foreground">These details print on the invoices of your company.</p>
      <div className="divide-y rounded-2xl border bg-card">
        <Field
          label="GSTIN"
          hint="15 letters and digits"
          maxLength={15}
          value={form.gstin}
          onChange={(v) => set({ gstin: v.toUpperCase() })}
        />
        <Field
          label="PAN"
          hint="Shows on GST invoices only"
          maxLength={10}
          value={form.pan}
          onChange={(v) => set({ pan: v.toUpperCase() })}
        />
        <Field label="Bank name" maxLength={80} value={form.bank_name} onChange={(v) => set({ bank_name: v })} />
        <Field
          label="Account number"
          inputMode="numeric"
          maxLength={24}
          value={form.account_number}
          onChange={(v) => set({ account_number: v })}
        />
        <Field label="IFSC" maxLength={11} value={form.ifsc} onChange={(v) => set({ ifsc: v.toUpperCase() })} />
      </div>
      <ErrorBanner message={errorText(save.error)} />
      <Button className="mt-4 h-12 w-full" disabled={save.isPending} onClick={() => save.mutate()}>
        {save.isPending ? 'Saving…' : 'Save company details'}
      </Button>
    </>
  );
}

// The staff types of the company: the kinds of work that an invoice lists.
export function StaffTypes() {
  return <Gate title="Staff types">{(d) => <TypeList types={d.staff_types} />}</Gate>;
}

function TypeList({
  types,
}: {
  types: ReturnType<typeof useBilling>['data'] extends infer T
    ? T extends { staff_types: infer S }
      ? S
      : never
    : never;
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState('');
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['billing'] });
    queryClient.invalidateQueries({ queryKey: ['staff-types'] });
  };
  const add = useMutation({
    mutationFn: () => api('/api/billing/staff-types', { method: 'POST', body: JSON.stringify({ name }) }),
    onSuccess: () => {
      setName('');
      toast('Staff type added');
      refresh();
    },
  });
  const patch = useMutation({
    mutationFn: ({ id, change }: { id: string; change: Record<string, unknown> }) =>
      api(`/api/billing/staff-types/${id}`, { method: 'PATCH', body: JSON.stringify(change) }),
    onSuccess: () => {
      toast('Saved');
      refresh();
    },
  });
  return (
    <>
      <p className="mb-3 text-sm text-muted-foreground">
        Examples: Security guard, Super security officer, Housekeeping. The default type is used for a guard with no
        type.
      </p>
      <ul className="flex flex-col gap-2.5">
        {types.map((t) => (
          <li key={t.id} className="rounded-2xl border bg-card p-4">
            <strong className={`block text-base ${t.active ? '' : 'text-muted-foreground'}`}>
              {t.name}
              {t.is_default ? ' · Default' : ''}
              {t.active ? '' : ' · Off'}
            </strong>
            <div className="mt-2 flex flex-wrap gap-2">
              {!t.is_default && t.active && (
                <Button
                  variant="outline"
                  className="h-11"
                  onClick={() => patch.mutate({ id: t.id, change: { is_default: true } })}
                >
                  Make default
                </Button>
              )}
              {!t.is_default && (
                <Button
                  variant="outline"
                  className="h-11"
                  onClick={() => patch.mutate({ id: t.id, change: { active: !t.active } })}
                >
                  {t.active ? 'Turn off' : 'Turn on'}
                </Button>
              )}
            </div>
          </li>
        ))}
        {types.length === 0 && <p className="text-sm text-muted-foreground">No staff types yet.</p>}
      </ul>
      <h2 className="mt-6 mb-2.5 text-base font-bold">Add a staff type</h2>
      <div className="flex gap-2">
        <Input
          aria-label="Staff type name"
          className="h-11"
          maxLength={60}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <Button className="h-11" disabled={!name.trim() || add.isPending} onClick={() => add.mutate()}>
          Add
        </Button>
      </div>
      <ErrorBanner message={errorText(add.error) || errorText(patch.error)} />
    </>
  );
}

// For each site: the billing address, the GST choice and the unit price of each staff type.
export function SitePrices() {
  return (
    <Gate title="Site prices">{(d) => <SiteList sites={d.sites} types={d.staff_types.filter((t) => t.active)} />}</Gate>
  );
}

function SiteList({ sites, types }: { sites: SiteBilling[]; types: { id: string; name: string }[] }) {
  return (
    <>
      <p className="mb-3 text-sm text-muted-foreground">The unit price is for one guard for one day, in rupees.</p>
      {types.length === 0 && <p className="mb-3 text-sm text-muted-foreground">Add a staff type first.</p>}
      <ul className="flex flex-col gap-2.5">
        {sites.map((s) => (
          <SiteCard key={s.id} site={s} types={types} />
        ))}
        {sites.length === 0 && <p className="text-sm text-muted-foreground">No sites yet.</p>}
      </ul>
    </>
  );
}

function SiteCard({ site, types }: { site: SiteBilling; types: { id: string; name: string }[] }) {
  const queryClient = useQueryClient();
  const [address, setAddress] = useState(site.billing_address);
  const [gstin, setGstin] = useState(site.gstin);
  const [gst, setGst] = useState(site.gst_enabled);
  const [prices, setPrices] = useState<Record<string, string>>(
    Object.fromEntries(types.map((t) => [t.id, site.prices[t.id] !== undefined ? String(site.prices[t.id]) : ''])),
  );
  const save = useMutation({
    mutationFn: () =>
      api(`/api/billing/sites/${site.id}`, {
        method: 'PUT',
        body: JSON.stringify({
          billing_address: address,
          gstin,
          gst_enabled: gst,
          prices: Object.fromEntries(types.map((t) => [t.id, prices[t.id] === '' ? null : Number(prices[t.id])])),
        }),
      }),
    onSuccess: () => {
      toast('Saved');
      queryClient.invalidateQueries({ queryKey: ['billing'] });
    },
  });
  return (
    <li className="rounded-2xl border bg-card p-4">
      <strong className="block text-base">{shortLoc(site.name)}</strong>
      <label className="mt-2 block text-sm">
        Billing address
        <Input className="mt-1 h-11" maxLength={300} value={address} onChange={(e) => setAddress(e.target.value)} />
      </label>
      <label className="mt-3 flex min-h-11 items-center justify-between gap-3 text-sm">
        <span>Add GST to the invoice</span>
        <Switch checked={gst} onCheckedChange={setGst} aria-label={`GST for ${shortLoc(site.name)}`} />
      </label>
      {gst && (
        <label className="block text-sm">
          Site GSTIN (optional)
          <Input
            className="mt-1 h-11"
            maxLength={15}
            value={gstin}
            onChange={(e) => setGstin(e.target.value.toUpperCase())}
          />
        </label>
      )}
      <div className="mt-3 grid grid-cols-2 gap-3">
        {types.map((t) => (
          <label key={t.id} className="text-sm">
            {t.name}
            <Input
              inputMode="decimal"
              className="mt-1 h-11"
              value={prices[t.id] ?? ''}
              onChange={(e) => setPrices((p) => ({ ...p, [t.id]: e.target.value.replace(/[^0-9.]/g, '') }))}
            />
          </label>
        ))}
      </div>
      <ErrorBanner message={errorText(save.error)} />
      <Button className="mt-3 h-11 w-full" disabled={save.isPending} onClick={() => save.mutate()}>
        {save.isPending ? 'Saving…' : 'Save'}
      </Button>
    </li>
  );
}
