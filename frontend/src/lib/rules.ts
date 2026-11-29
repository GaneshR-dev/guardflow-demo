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
