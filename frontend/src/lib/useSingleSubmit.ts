import { useRef } from 'react';

// Run an action one time for each tap. A fast double tap comes before React disables the button,
// so this flag blocks the second tap until the action ends.
// Use: const once = useSingleSubmit(); … once(() => save.mutateAsync());
//
// closesOnSuccess: use it in a form that closes (or leaves the screen) after a successful save.
// The flag then stays on after success. A fast reply can end the action before React removes the
// form (a route change renders in a transition), and a second tap would save again.
// The flag goes off after a failure, so the user can try again.
export function useSingleSubmit({ closesOnSuccess = false }: { closesOnSuccess?: boolean } = {}) {
  const busy = useRef(false);
  return (run: () => Promise<unknown>) => {
    if (busy.current) return;
    busy.current = true;
    run().then(
      () => {
        if (!closesOnSuccess) busy.current = false;
      },
      () => {
        // The mutation shows its own error (useMutation keeps it in `error`), so nothing to do here.
        busy.current = false;
      },
    );
  };
}
