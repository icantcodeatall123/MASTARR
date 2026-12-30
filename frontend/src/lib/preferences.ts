import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect } from "react";
import { api } from "@/lib/api";

/** How the UI is set up for the signed-in user (poster options and sizes, views), kept on the server with the user
 * (GET/PATCH /auth/me/preferences) so it survives a new browser, port or computer. A copy in this browser's storage
 * gives the first paint the right value before the server answers. */
type Preferences = Record<string, unknown>;

const KEY = ["preferences"];
const LOCAL = "mastarr.pref.";

function readLocal(key: string): unknown {
  try {
    const raw = localStorage.getItem(LOCAL + key);
    return raw === null ? undefined : JSON.parse(raw);
  } catch {
    return undefined;
  }
}

function writeLocal(key: string, value: unknown) {
  try {
    if (value === undefined) localStorage.removeItem(LOCAL + key);
    else localStorage.setItem(LOCAL + key, JSON.stringify(value));
  } catch {
    /* storage unavailable: the server still has it */
  }
}

export function usePreferences() {
  return useQuery({ queryKey: KEY, queryFn: () => api<Preferences>("/auth/me/preferences"), staleTime: Infinity, retry: 1 });
}

/** One preference, read only (for components drawn many times over, like poster cards). */
export function usePreferenceValue<T>(key: string, fallback: T, valid: (value: unknown) => value is T): T {
  const { data, isSuccess } = usePreferences();
  const stored = isSuccess ? data?.[key] : readLocal(key);
  return valid(stored) ? stored : fallback;
}

/** One preference: the saved value when it passes `valid`, else `fallback`. Setting it saves at once. */
export function usePreference<T>(key: string, fallback: T, valid: (value: unknown) => value is T = (v): v is T => v !== undefined && v !== null): [T, (value: T) => void] {
  const qc = useQueryClient();
  const { data, isSuccess } = usePreferences();
  const save = useMutation({
    mutationFn: (changes: Preferences) => api<Preferences>("/auth/me/preferences", { method: "PATCH", body: changes }),
    onSuccess: (saved) => qc.setQueryData(KEY, saved),
  });
  const stored = isSuccess ? data?.[key] : readLocal(key);
  const value = valid(stored) ? stored : fallback;
  const saved = isSuccess ? data?.[key] : undefined;
  useEffect(() => {
    if (isSuccess) writeLocal(key, saved);
  }, [isSuccess, key, saved]);
  const set = useCallback(
    (next: T) => {
      qc.setQueryData<Preferences>(KEY, (prev) => ({ ...prev, [key]: next }));
      writeLocal(key, next);
      save.mutate({ [key]: next });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key, qc],
  );
  return [value, set];
}
