// Types for the API answers that the shared code uses. Add a type here when a screen
// moves to React and needs a new endpoint. Keep the names the same as the server fields.

export type Role = 'owner' | 'admin' | 'supervisor';

export interface User {
  id: string;
  name: string;
  role: Role;
  company_id: string | null;
}

export interface LoginResponse {
  token: string;
  user: User;
}

export interface Shift {
  // The stable shift ID. Send it back on a shift save, so links to the shift stay.
  id?: string;
  // The name that the admin gave. Null when the shift has no name (then the app shows `name`).
  label?: string | null;
  // The display name from the server (issue #52): the label or the suggested name, with " 2" for a
  // second shift with the same name. Missing on an older server (then use displayNames()).
  name?: string;
  shift_start: string;
  shift_end: string;
}

// An active shift of a site, as GET /api/attendance and the check-in answer give it.
export interface SiteShift {
  id: string;
  label: string | null;
  // The display name (issue #52). Missing on an older server.
  name?: string;
  shift_start: string;
  shift_end: string;
  // Guards the site needs in this shift. Missing on an older server.
}

export interface Location {
  id: string;
  name: string;
  area: string;
  assigned_count: number;
  disabled_count?: number;
  active: number;
  shift_start?: string | null;
  shift_end?: string | null;
  shifts?: Shift[];
}

export type AttendanceStatus = 'checked_in' | 'completed' | 'not_in';

export interface Health {
  status: string;
  demo_mode?: boolean;
}

export interface TodayCounts {
  checked_in: number;
  completed: number;
  not_in: number;
}

export interface DashboardLocation extends Location {
  today: TodayCounts;
}

export interface Dashboard {
  day: string;
  employees: number;
  checked_in: number;
  completed: number;
  not_checked_in: number;
  locations: DashboardLocation[];
}

// On time: the check-in is in the check-in buffer around the shift start. Late: after the buffer.
export type Arrival = 'on_time' | 'late';

export interface AttendanceRecord {
  // The attendance record ID. Empty for a guard with no record today.
  id: string | null;
  employee_id: string;
  name: string;
  role?: string;
  location_id: string | null;
  status: AttendanceStatus;
  check_in: string | null;
  check_out: string | null;
  // True for a guard from another site who checked in here.
  adhoc?: boolean;
  // The shift of the record, copied at check-in. Null for a guard with no record, or an old record.
  shift_id?: string | null;
  shift_label?: string | null;
  shift_start?: string | null;
  shift_end?: string | null;
  // The usual shift of the guard ("No fixed shift" = null).
  default_shift_id?: string | null;
  // Issue #46. Null for a guard with no record, an old record, or a check-in outside all shift windows.
  arrival?: Arrival | null;
  // The times that the client pays for, in the format of check_in and check_out.
  billed_check_in?: string | null;
  billed_check_out?: string | null;
  // The real clock times, saved when the site resets to the shift defaults.
  actual_check_in?: string | null;
  actual_check_out?: string | null;
}

export interface StaleOpen {
  day: string;
  employee_id: string;
  name: string;
  check_in: string | null;
  location_id: string;
}

export interface AttendanceAnswer {
  day: string;
  summary: { checked_in: number; completed: number; not_in: number };
  rows: AttendanceRecord[];
  stale_open: StaleOpen[];
  // Guards still checked in after their shift ended. Missing on an older server.
  missed_checkouts?: { id: string; employee_id: string; name: string; check_in: string | null; day: string }[];
  // The active shifts of the site, in position order. Missing on an older server.
  shifts?: SiteShift[];
  usual_shift_enabled?: boolean;
  // Not in the #46 contract. The app uses it when a server sends it, else it reads the rules.
  checkout_buffer_minutes?: number;
}

export interface LookupMatch {
  id: string;
  name: string;
  role?: string;
  location_id: string | null;
  location_name: string | null;
  active: number;
}

export interface CheckinAnswer {
  requires_confirmation?: boolean;
  prior_shifts?: number;
  employee_id: string;
  name: string;
  // The shift that the server picked for the check-in.
  shift?: SiteShift | null;
}

export interface CheckoutAnswer {
  employee_id: string;
  name: string;
  // Set when the check-out closed a check-in left open from an earlier day.
  note?: string;
}

export interface AddGuardAnswer {
  id: string;
  warning?: string | null;
}

export interface AccessUser {
  id: string;
  name: string;
  role: 'admin' | 'supervisor' | 'owner';
  active?: number;
  location_ids: string[];
}

export interface SettingsAnswer {
  profile: { id: string; name: string; role: Role; is_owner?: boolean; company_id: string | null };
  company: { id: string; name: string; active: number };
  locations: Location[];
  access: AccessUser[];
}

export interface Employee {
  id: string;
  name: string;
  phone: string;
  role: string;
  location_id: string | null;
  active: number;
  default_shift_id?: string | null;
}

export interface EmployeeImportAnswer {
  created: number;
  updated: number;
  warnings: string[];
}

export interface AuditRow {
  at: string;
  user_id: string;
  action: string;
  details: Record<string, unknown>;
  labels: {
    employee_name?: string | null;
    location_name?: string | null;
    from_name?: string | null;
    to_name?: string | null;
  };
}

// Sites that have no active supervisor after a change.
export interface AccessChange {
  id: string;
  unsupervised?: string[];
}

export interface ReportRow {
  day: string;
  employee_id: string;
  employee_name: string;
  location_id: string;
  location_name: string;
  status: AttendanceStatus;
  check_in: string | null;
  check_out: string | null;
  hours: number | null;
  shift_id?: string | null;
  shift_label?: string | null;
  shift_start?: string | null;
  shift_end?: string | null;
  // The usual shift of the guard. A "not_in" row goes under it when the usual shift is on.
  default_shift_id?: string | null;
  arrival?: Arrival | null;
  billed_check_in?: string | null;
  billed_check_out?: string | null;
}

export interface DayReport {
  month: string;
  day: string | null;
  rows: ReportRow[];
  usual_shift_enabled?: boolean;
}

export interface SummaryBucket {
  records: number;
  completed: number;
  checked_in: number;
  not_in: number;
  avg_hours: number | null;
  // Late check-ins (issue #46). Missing on an older server.
  late?: number;
}

export interface SiteBucket extends SummaryBucket {
  id: string;
  name: string;
  area: string;
  assigned_count: number;
  active: number;
}

// One shift on one day of a site report. `expected` is null when the usual shift is off.
export interface DayShift {
  shift_id: string | null;
  label: string | null;
  shift_start: string | null;
  shift_end: string | null;
  records: number;
  completed: number;
  checked_in: number;
  not_in: number;
  expected: number | null;
  late?: number;
}

export interface MonthSummary {
  month: string;
  location_id: string | null;
  totals: SummaryBucket;
  locations: SiteBucket[];
  // `shifts` comes only with a location_id.
  days: (SummaryBucket & { day: string; shifts?: DayShift[] })[];
  usual_shift_enabled?: boolean;
}

export interface AttendanceRules {
  usual_shift_enabled: boolean;
  // Minutes: 0, 15, 30, 45 or 60. Missing on an older server (then 60 and 0).
  checkin_buffer_minutes?: number;
  checkout_buffer_minutes?: number;
}

export interface HistoryMonth {
  month: string;
  checked_in: number;
  completed: number;
  not_in: number;
  total_records: number;
}
