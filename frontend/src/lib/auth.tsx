import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { forgetKept } from "@/lib/persist";
import type { AuthStatus, User } from "@/lib/types";

export const authKey = ["auth", "status"] as const;

export function useAuthStatus() {
  return useQuery({
    queryKey: authKey,
    queryFn: () => api<AuthStatus>("/auth/status"),
    staleTime: 60_000,
    retry: 1,
  });
}

/** The signed-in user. Only call inside routes guarded by RequireAuth. */
export function useCurrentUser(): User {
  const { data } = useAuthStatus();
  if (!data?.user) throw new Error("useCurrentUser called without a signed-in user");
  return data.user;
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { username: string; password: string }) => api<User>("/auth/login", { body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: authKey }),
  });
}

export function useSetup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { username: string; password: string }) => api<User>("/auth/setup", { body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: authKey }),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api("/auth/logout", { method: "POST" }),
    onSuccess: async () => {
      qc.clear();
      await forgetKept();
      window.location.assign("/login");
    },
  });
}
