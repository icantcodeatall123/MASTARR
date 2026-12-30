import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { formatDateTime, relativeTime } from "@/lib/utils";
import { SchemaForm } from "@/pages/settings/SchemaForm";

interface LinkStatus {
  state: "off" | "waiting" | "connected" | "backing_off" | "rejected";
  token_expires: string | null;
  last_success: string | null;
  last_error: string | null;
  retry_in: number | null;
}

const STATE_LABEL: Record<LinkStatus["state"], string> = {
  off: "Off",
  waiting: "Waiting for the first check",
  connected: "Connected",
  backing_off: "Supabase isn't answering",
  rejected: "Token rejected",
};

function TestButton({ values }: { values: Record<string, unknown> }) {
  const qc = useQueryClient();
  const test = useMutation({
    mutationFn: () =>
      api<{ ok: boolean }>("/dashboard-link/test", {
        method: "POST",
        body: { supabase_url: values.supabase_url ?? null, anon_key: values.anon_key ?? null, sync_token: values.sync_token ?? null },
      }),
    onSuccess: () => {
      toast.success("OK: Supabase accepted the token");
      qc.invalidateQueries({ queryKey: ["dashboard-link"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Button type="button" variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>
      {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
      Test
    </Button>
  );
}

function LinkStatusCard() {
  const { data } = useQuery({ queryKey: ["dashboard-link", "status"], queryFn: () => api<LinkStatus>("/dashboard-link/status"), refetchInterval: 30_000 });
  if (!data) return null;
  const expires = data.token_expires ? new Date(data.token_expires) : null;
  const soon = expires != null && expires.getTime() - Date.now() < 14 * 86_400_000;
  const rows: [string, React.ReactNode][] = [
    ["Status", <span className={data.state === "connected" ? "text-success" : data.state === "rejected" || data.state === "backing_off" ? "text-destructive" : undefined}>{STATE_LABEL[data.state]}</span>],
    ["Token expires", expires ? <span className={soon ? "text-warning" : undefined}>{expires.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" })}</span> : "—"],
    ["Last check", data.last_success ? <span title={formatDateTime(data.last_success)}>{relativeTime(data.last_success)}</span> : "—"],
  ];
  if (data.last_error) rows.push(["Error", data.retry_in != null ? `${data.last_error} · trying again in ${Math.max(1, Math.round(data.retry_in / 60))} min` : data.last_error]);
  return (
    <Card>
      <CardContent className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2 p-5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <span className="text-muted-foreground">{label}</span>
            <span className="min-w-0 tabular-nums">{value}</span>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

export function DashboardLinkSettingsPage() {
  return (
    <>
      <PageHeader title="Dashboard Link" />
      <div className="flex max-w-4xl flex-col gap-6">
        <LinkStatusCard />
        <SchemaForm sectionKey="dashboard_link" footer={(values) => <TestButton values={values} />} />
      </div>
    </>
  );
}
