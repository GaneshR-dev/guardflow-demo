import { useQuery } from '@tanstack/react-query';
import type { AttendanceRules } from '@/types/api';
import { api } from './api';

// The attendance rules of the company (Settings › Attendance rules). Admins and supervisors can read them.
export const useAttendanceRules = (enabled = true) =>
  useQuery({
    queryKey: ['attendance-rules'],
    enabled,
    staleTime: 60_000,
    queryFn: () => api<AttendanceRules>('/api/settings/attendance-rules'),
  });

// The buffer choices (issue #46). The server takes only these values (else 422).
export const BUFFER_CHOICES = [0, 15, 30, 45, 60] as const;
// The values of an older server that does not send the buffers.
export const DEFAULT_CHECKIN_BUFFER = 60;
export const DEFAULT_CHECKOUT_BUFFER = 0;

export const checkinBuffer = (r?: AttendanceRules) => r?.checkin_buffer_minutes ?? DEFAULT_CHECKIN_BUFFER;
export const checkoutBuffer = (r?: AttendanceRules) => r?.checkout_buffer_minutes ?? DEFAULT_CHECKOUT_BUFFER;
