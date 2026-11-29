import { renderHook } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { useSingleSubmit } from './useSingleSubmit';

// Let the promise of the action settle, as a fast reply does.
const settle = () => new Promise((r) => setTimeout(r, 0));

describe('useSingleSubmit', () => {
  test('a second tap while the action runs does nothing', async () => {
    const { result } = renderHook(() => useSingleSubmit());
    let finish = () => {};
    const run = vi.fn(() => new Promise<void>((r) => (finish = r)));
    result.current(run);
    result.current(run);
    expect(run).toHaveBeenCalledTimes(1);
    finish();
    await settle();
  });

  test('a form that stays open can save again after a success', async () => {
    const { result } = renderHook(() => useSingleSubmit());
    const run = vi.fn(() => Promise.resolve());
    result.current(run);
    await settle();
    result.current(run);
    expect(run).toHaveBeenCalledTimes(2);
  });

  test('a form that closes on success does not save again after a fast reply', async () => {
    const { result } = renderHook(() => useSingleSubmit({ closesOnSuccess: true }));
    const run = vi.fn(() => Promise.resolve());
    result.current(run);
    await settle();
    result.current(run);
    expect(run).toHaveBeenCalledTimes(1);
  });

  test('a form that closes on success can try again after a failure', async () => {
    const { result } = renderHook(() => useSingleSubmit({ closesOnSuccess: true }));
    const run = vi.fn(() => Promise.reject(new Error('409')));
    result.current(run);
    await settle();
    result.current(run);
    expect(run).toHaveBeenCalledTimes(2);
    await settle();
  });
});
