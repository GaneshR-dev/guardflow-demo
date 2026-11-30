import { useState } from 'react';
import { Label } from '@/components/ui/label';
import { PasswordInput } from '@/components/PasswordInput';

const MISMATCH = 'Passwords do not match.';

interface Props {
  id: string;
  label: string;
  password: string;
  confirm: string;
  onPassword: (v: string) => void;
  onConfirm: (v: string) => void;
  disabled?: boolean;
  className?: string;
}

// A new password and a "Confirm password" field, each with a show/hide button. The confirm value
// is only for this check: do not send it to the server. The server keeps its own password rules.
export function NewPasswordFields({ id, label, password, confirm, onPassword, onConfirm, disabled, className }: Props) {
  const [left, setLeft] = useState(false);
  // Do not show the error at the first letter: wait until the confirm value is as long as the
  // password, or until the user leaves the field. Save stays disabled until they match.
  const mismatch = confirm !== '' && confirm !== password && (left || confirm.length >= password.length);
  const errorId = `${id}-confirm-error`;
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>{label}</Label>
        <PasswordInput
          id={id}
          required
          minLength={8}
          maxLength={100}
          autoComplete="new-password"
          placeholder="At least 8 characters"
          value={password}
          disabled={disabled}
          onChange={(e) => onPassword(e.target.value)}
          className={className}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-confirm`}>Confirm password</Label>
        <PasswordInput
          id={`${id}-confirm`}
          required
          maxLength={100}
          autoComplete="new-password"
          value={confirm}
          disabled={disabled}
          aria-invalid={mismatch || undefined}
          aria-describedby={mismatch ? errorId : undefined}
          onChange={(e) => onConfirm(e.target.value)}
          onBlur={() => setLeft(true)}
          className={className}
        />
        {mismatch && (
          <p id={errorId} role="alert" className="text-[13px] font-semibold text-red-text">
            {MISMATCH}
          </p>
        )}
      </div>
    </>
  );
}
