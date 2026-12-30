import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Loader2, Play, Save } from "lucide-react";
import { type FormEvent, Fragment, useEffect, useState } from "react";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/menus";
import { Card, CardContent, Label, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import type { TaskInfo } from "@/lib/types";
import { cn, formatInterval, relativeTime } from "@/lib/utils";
import { InfoTip } from "@/pages/settings/SchemaForm";

export interface ScheduleItem {
  key: string;
  group: string;
  title: string;
  description: string;
  seconds: number;
  choices: number[];
  /** The scheduler tasks it drives (Run now runs them); none for one a loop reads on every pass. */
  tasks: string[];
  /** Why it has nothing to do whatever its schedule ("Recycle Bin off"): struck through. */
  off?: string | null;
}

/** "Every 5 minutes", "Every hour", "Every 3 days", "Off". */
export function scheduleLabel(seconds: number): string {
  if (seconds <= 0) return "Off";
  const unit = (n: number, one: string) => (n === 1 ? `Every ${one}` : `Every ${n} ${one}s`);
  if (seconds % 86400 === 0) return unit(seconds / 86400, "day");
  if (seconds % 3600 === 0) return unit(seconds / 3600, "hour");
  if (seconds % 60 === 0) return unit(seconds / 60, "minute");
  return unit(seconds, "second");
}

/** When a job's tasks last ran and run next, and whether the last run failed. */
function LastRun({ tasks }: { tasks: TaskInfo[] }) {
  if (!tasks.length) return null;
  const running = tasks.some((t) => t.running);
  const last = tasks.map((t) => t.last_execution).filter(Boolean).sort().at(-1);
  const next = tasks.map((t) => t.next_run).filter(Boolean).sort()[0];
  const failed = tasks.find((t) => t.last_status === "failed");
  return (
    <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
      {failed && (
        <Tooltip content={failed.last_error ?? "Failed"}>
          <CircleAlert className="size-3.5 shrink-0 text-destructive" aria-label="The last run failed" />
        </Tooltip>
      )}
      <span className="truncate">
        {running ? "Running now" : last ? `Ran ${relativeTime(last)}` : "Never run"}
        {next && !running ? ` · next ${relativeTime(next)}` : ""}
      </span>
    </p>
  );
}

/** System > Schedules: how often every automatic job runs (GET/PUT /schedules), when each last ran, and Run now. The
 * tasks no schedule drives are listed under Other Tasks with their fixed timing. */
export function SchedulesPage() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["schedules"], queryFn: () => api<ScheduleItem[]>("/schedules") });
  const { data: tasks } = useQuery({
    queryKey: ["system", "tasks"],
    queryFn: () => api<TaskInfo[]>("/system/tasks"),
    // asked often while one runs, so its row shows when it's done
    refetchInterval: (query) => (query.state.data?.some((t) => t.running) ? 2_000 : 30_000),
  });
  const [values, setValues] = useState<Record<string, number>>({});
  const saved = Object.fromEntries((data ?? []).map((i) => [i.key, i.seconds]));
  useEffect(() => {
    if (data) setValues(Object.fromEntries(data.map((i) => [i.key, i.seconds])));
  }, [data]);

  const save = useMutation({
    mutationFn: (changes: Record<string, number>) => api<ScheduleItem[]>("/schedules", { method: "PUT", body: changes }),
    onSuccess: (items) => {
      qc.setQueryData(["schedules"], items);
      qc.invalidateQueries({ queryKey: ["system", "tasks"] });
      qc.invalidateQueries({ queryKey: ["settings"] });
      toast.success("Schedules saved");
    },
    onError: (e) => toast.error("Couldn't save the schedules", { description: errorMessage(e) }),
  });
  const run = useMutation({
    mutationFn: async ({ names }: { title: string; names: string[] }) => {
      for (const name of names) await api(`/system/tasks/${name}/run`, { method: "POST" });
    },
    onSuccess: (_, { title }) => {
      toast.success(`${title} started`);
      qc.invalidateQueries({ queryKey: ["system", "tasks"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const byName = new Map((tasks ?? []).map((t) => [t.name, t]));
  const driven = new Set((data ?? []).flatMap((i) => i.tasks));
  const others = (tasks ?? []).filter((t) => !driven.has(t.name));
  const changes = Object.fromEntries(Object.entries(values).filter(([key, v]) => v !== saved[key]));
  const dirty = Object.keys(changes).length > 0;
  const groups = [...new Set((data ?? []).map((i) => i.group))];
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (dirty) save.mutate(changes);
  };

  const runNow = (title: string, own: TaskInfo[]) => {
    const running = own.some((t) => t.running) || (run.isPending && run.variables?.title === title);
    return (
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="justify-self-start sm:justify-self-end"
        disabled={!own.length || running}
        onClick={() => run.mutate({ title, names: own.map((t) => t.name) })}
        aria-label={running ? `${title} is running` : `Run ${title} now`}
      >
        {running ? <Loader2 className="animate-spin" /> : <Play />}
        {running ? "Running" : "Run now"}
      </Button>
    );
  };

  const heading = (title: string, first: boolean) => <h3 className={cn("col-span-full text-sm font-medium", !first && "mt-2 border-t pt-5")}>{title}</h3>;

  return (
    <>
      <PageHeader title="Schedules" />
      <div className="max-w-4xl">
        {isLoading || !data ? (
          <Card>
            <CardContent className="flex flex-col gap-5">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="flex flex-col gap-2">
                  <Skeleton className="h-4 w-40" />
                  <Skeleton className="h-9 w-full" />
                </div>
              ))}
            </CardContent>
          </Card>
        ) : data.length === 0 ? (
          <Card>
            <CardContent>
              <p className="py-4 text-center text-sm text-muted-foreground">No schedules to set.</p>
            </CardContent>
          </Card>
        ) : (
          <Card>
            <form onSubmit={submit}>
              {/* one grid for every row, so the intervals and the Run now buttons line up down the page */}
              <CardContent className="grid grid-cols-1 items-center gap-x-4 gap-y-4 sm:grid-cols-[minmax(0,1fr)_auto_auto]">
                {groups.map((group, i) => (
                  <Fragment key={group}>
                    {heading(group, i === 0)}
                    {data
                      .filter((item) => item.group === group)
                      .map((item) => {
                        const own = item.tasks.map((name) => byName.get(name)).filter((t): t is TaskInfo => !!t);
                        return (
                          <Fragment key={item.key}>
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <Label htmlFor={`schedule-${item.key}`} className={cn(item.off && "text-muted-foreground line-through")}>
                                  {item.title}
                                </Label>
                                <InfoTip text={item.description} />
                              </div>
                              {item.off ? <p className="mt-0.5 text-xs text-muted-foreground">{item.off}</p> : <LastRun tasks={own} />}
                            </div>
                            {item.off ? (
                              <Select id={`schedule-${item.key}`} value="off" onValueChange={() => {}} options={[{ value: "off", label: item.off }]} disabled />
                            ) : (
                              <Select
                                id={`schedule-${item.key}`}
                                value={String(values[item.key] ?? item.seconds)}
                                onValueChange={(v) => setValues((prev) => ({ ...prev, [item.key]: Number(v) }))}
                                options={item.choices.map((s) => ({ value: String(s), label: scheduleLabel(s) }))}
                              />
                            )}
                            {item.tasks.length && !item.off ? runNow(item.title, own) : <span aria-hidden />}
                          </Fragment>
                        );
                      })}
                  </Fragment>
                ))}
                {others.length > 0 && (
                  <>
                    {heading("Other Tasks", false)}
                    {others.map((t) => (
                      <Fragment key={t.name}>
                        <div className="min-w-0">
                          <span className="text-sm font-medium">{t.title}</span>
                          <LastRun tasks={[t]} />
                        </div>
                        <span className="text-sm text-muted-foreground">{formatInterval(t.interval_seconds)}</span>
                        {runNow(t.title, [t])}
                      </Fragment>
                    ))}
                  </>
                )}
              </CardContent>
              <div className="flex flex-wrap justify-end gap-2 border-t px-5 py-3">
                <Button type="button" variant="ghost" disabled={!dirty || save.isPending} onClick={() => setValues(saved)}>
                  Discard
                </Button>
                <Button type="submit" disabled={!dirty || save.isPending}>
                  {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
                  Save
                </Button>
              </div>
            </form>
          </Card>
        )}
      </div>
    </>
  );
}
