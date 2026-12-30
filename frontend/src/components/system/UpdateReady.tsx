import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowUpCircle, Loader2, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { Restarting } from "@/components/system/Restarting";
import { Button } from "@/components/ui/button";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import type { UpdateStatus } from "@/lib/types";

/** Restarts the Windows app into the update it has downloaded (POST /system/updates/install). */
export function useInstallUpdate() {
  const [version, setVersion] = useState<string | null>(null);
  const install = useMutation({
    mutationFn: () => api<{ version: string }>("/system/updates/install", { method: "POST" }),
    onSuccess: (r) => setVersion(r.version),
    onError: (e) => toast.error("Couldn't update", { description: errorMessage(e) }),
  });
  return { install, overlay: version ? <Restarting title={`Updating to Mastarr ${version}`} to="/" /> : null };
}

/** Across the top of every page once the Windows app has an update downloaded: restart to update. Closing it hides it
 * until the next version, or the next time the window opens. */
export function UpdateReady() {
  const user = useCurrentUser();
  const { data } = useQuery({ queryKey: ["system", "updates"], queryFn: () => api<UpdateStatus>("/system/updates"), enabled: user.is_admin, staleTime: 30 * 60_000 });
  const [closed, setClosed] = useState<string | null>(null);
  const { install, overlay } = useInstallUpdate();
  if (overlay) return overlay;
  if (!data?.ready || data.ready === closed) return null;
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b bg-primary/10 px-4 py-2.5 text-sm sm:px-6 lg:px-8">
      <ArrowUpCircle className="size-4 shrink-0 text-primary" />
      <p className="min-w-0 flex-1">
        <span className="font-medium">{`Mastarr ${data.ready} is ready.`}</span> <span>Restart to update.</span>{" "}
        <Link to="/system/updates" className="text-primary hover:underline">
          What's new
        </Link>
      </p>
      <Button size="sm" onClick={() => install.mutate()} disabled={install.isPending}>
        {install.isPending && <Loader2 className="animate-spin" />} Restart to update
      </Button>
      <Button variant="ghost" size="icon-sm" aria-label="Later" onClick={() => setClosed(data.ready)}>
        <X />
      </Button>
    </div>
  );
}
