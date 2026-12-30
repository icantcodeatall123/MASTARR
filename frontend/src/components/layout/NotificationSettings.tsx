import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label, Skeleton, Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";

/** What the bell can tell you (`GET /notifications/kinds`). */
export interface NotificationKind {
  kind: string;
  group: string;
  label: string;
  on: boolean;
}

// not under ["notifications"]: each new notification refetches that
const KINDS_KEY = ["notification-kinds"];

export function useNotificationKinds() {
  return useQuery({ queryKey: KINDS_KEY, queryFn: () => api<NotificationKind[]>("/notifications/kinds"), staleTime: 5 * 60_000 });
}

/** Turns one kind on or off: the switch moves before the server answers, and the bell drops (or brings back) what it
 * holds of that kind. */
export function useSetNotificationKind() {
  const qc = useQueryClient();
  const { mutate } = useMutation({
    mutationFn: (off: string[]) => api<NotificationKind[]>("/notifications/kinds", { method: "PUT", body: { off } }),
    onMutate: (off) => {
      const before = qc.getQueryData<NotificationKind[]>(KINDS_KEY);
      qc.setQueryData<NotificationKind[]>(KINDS_KEY, (kinds) => kinds?.map((k) => ({ ...k, on: !off.includes(k.kind) })));
      return { before };
    },
    onError: (e, _off, context) => {
      qc.setQueryData(KINDS_KEY, context?.before);
      toast.error("Couldn't save your notifications", { description: errorMessage(e) });
    },
    onSuccess: (kinds) => qc.setQueryData(KINDS_KEY, kinds),
    onSettled: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });
  return useCallback(
    (kind: string, on: boolean) => {
      const kinds = qc.getQueryData<NotificationKind[]>(KINDS_KEY) ?? [];
      mutate(kinds.filter((k) => (k.kind === kind ? !on : !k.on)).map((k) => k.kind));
    },
    [qc, mutate],
  );
}

/** The bell's settings: a switch for each kind of notification, in its group. */
export function NotificationSettings({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { data: kinds = [], isLoading } = useNotificationKinds();
  const setKind = useSetNotificationKind();
  const groups = [...new Set(kinds.map((k) => k.group))];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>Notifications</DialogTitle>
        </DialogHeader>
        {isLoading ? (
          <div className="flex flex-col gap-3">
            {Array.from({ length: 6 }, (_, i) => (
              <Skeleton key={i} className="h-6" />
            ))}
          </div>
        ) : (
          <div className="flex flex-col gap-5">
            {groups.map((group) => (
              <section key={group}>
                <h3 className="mb-1 text-sm font-medium text-muted-foreground">{group}</h3>
                <ul className="divide-y">
                  {kinds
                    .filter((k) => k.group === group)
                    .map((k) => (
                      <li key={k.kind} className="flex items-center justify-between gap-4 py-2">
                        <Label htmlFor={`notify-${k.kind}`} className="font-normal">
                          {k.label}
                        </Label>
                        <Switch id={`notify-${k.kind}`} checked={k.on} onCheckedChange={(on) => setKind(k.kind, on)} />
                      </li>
                    ))}
                </ul>
              </section>
            ))}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
