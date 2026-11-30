import { toast as sonner } from 'sonner';

// Confirm a finished action: saved, checked in, checked out, downloaded.
// Do not use a toast for a failure that stops the user, or when a screen only loads data.
// `description` is an optional second line, for example "Night shift · 8:31 pm".
export const toast = (text: string, description?: string) => sonner(text, { duration: 2400, description });
