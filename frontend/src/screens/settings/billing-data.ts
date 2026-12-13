import { useQuery } from '@tanstack/react-query';
import { api } from '@/lib/api';

export interface StaffType {
  id: string;
  name: string;
  active: boolean;
  is_default: boolean;
}
export interface CompanyBilling {
  gstin: string;
  pan: string;
  bank_name: string;
  account_number: string;
  ifsc: string;
}
export interface SiteBilling {
  id: string;
  name: string;
  active: boolean;
  billing_address: string;
  gstin: string;
  gst_enabled: boolean;
  prices: Record<string, number>;
}
export interface BillingOverview {
  company: CompanyBilling;
  staff_types: StaffType[];
  sites: SiteBilling[];
}

export const useBilling = () =>
  useQuery({ queryKey: ['billing'], queryFn: () => api<BillingOverview>('/api/billing/overview') });
