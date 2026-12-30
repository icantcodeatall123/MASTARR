import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, CircleAlert, Copy, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { fieldClass, Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import type { NasShare } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Settings > NAS > Add Windows drives: paste what `net use` prints on the Windows PC, tick the drives, use a login
 * Mastarr already has (it never comes to the browser) or another one, and they're added as shares, each tested. */

interface Mapped {
  drives: { letter: string; host: string; share: string; added: boolean }[];
  logins: { id: number; shown_as: string; host: string; username: string }[];
}

interface ImportResult {
  results: { letter: string; ok: boolean; message: string }[];
  shares: NasShare[];
}

const COMMAND = "net use";

export function WindowsDrivesDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [found, setFound] = useState<Mapped | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [login, setLogin] = useState("other");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [results, setResults] = useState<ImportResult["results"] | null>(null);
  useEffect(() => {
    if (!open) return;
    setText("");
    setFound(null);
    setResults(null);
    setUsername("");
    setPassword("");
  }, [open]);

  const parse = useMutation({
    mutationFn: () => api<Mapped>("/nas/mapped", { method: "POST", body: { text } }),
    onSuccess: (r) => {
      setFound(r);
      setChosen(new Set(r.drives.filter((d) => !d.added).map((d) => d.letter)));
      setLogin(r.logins[0] ? String(r.logins[0].id) : "other");
      if (r.drives.length === 0) toast.error("No network drives in that", { description: "Paste everything net use printed, including the lines with the drive letters." });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const add = useMutation({
    mutationFn: () => {
      const drives = (found?.drives ?? []).filter((d) => chosen.has(d.letter)).map(({ letter, host, share }) => ({ letter, host, share }));
      const how = login === "other" ? { username, password } : login === "guest" ? { username: "", password: "" } : { login_from: Number(login) };
      return api<ImportResult>("/nas/import", { method: "POST", body: { drives, ...how } });
    },
    onSuccess: (r) => {
      qc.setQueryData(["nas"], (old: { available: boolean; shares: NasShare[] } | undefined) => (old ? { ...old, shares: r.shares } : old));
      void qc.invalidateQueries({ queryKey: ["system", "health"] });
      const ok = r.results.filter((x) => x.ok);
      if (ok.length === r.results.length) {
        toast.success(ok.length === 1 ? `${ok[0].letter}:\\ added` : `${ok.length} drives added`);
        onOpenChange(false);
      } else {
        setResults(r.results);
      }
    },
    onError: (e) => toast.error("Couldn't add them", { description: errorMessage(e) }),
  });

  const toggle = (letter: string) =>
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(letter)) next.delete(letter);
      else next.add(letter);
      return next;
    });
  const options = [
    ...(found?.logins ?? []).map((l) => ({ value: String(l.id), label: `${l.shown_as}'s login (${l.username})` })),
    { value: "other", label: "Another login" },
    { value: "guest", label: "No login (guest)" },
  ];
  const result = (letter: string) => results?.find((r) => r.letter === letter);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="max-w-xl">
        <DialogHeader>
          <DialogTitle>Add Your Windows Drives</DialogTitle>
        </DialogHeader>
        {!found ? (
          <div className="flex flex-col gap-3 text-sm">
            <p>
              On the Windows PC, open Command Prompt or PowerShell, run{" "}
              <button
                type="button"
                className="inline-flex items-center gap-1 rounded-md bg-secondary px-1.5 py-0.5 font-medium"
                onClick={() => navigator.clipboard.writeText(COMMAND).then(() => toast.success("Copied"))}
              >
                {COMMAND} <Copy className="size-3" />
              </button>{" "}
              and paste what it prints here.
            </p>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={8}
              spellCheck={false}
              aria-label="What net use printed"
              placeholder={"OK           M:        \\\\192.168.1.10\\media      Microsoft Windows Network"}
              className={`w-full px-3 py-2 text-[13px] ${fieldClass}`}
            />
          </div>
        ) : (
          <div className="flex flex-col gap-4 text-sm">
            {found.drives.length === 0 ? (
              <p className="text-muted-foreground">No network drives were in what you pasted.</p>
            ) : (
              <ul className="flex flex-col divide-y rounded-xl border">
                {found.drives.map((d) => {
                  const r = result(d.letter);
                  return (
                    <li key={d.letter} className="flex items-center gap-3 px-4 py-2.5">
                      <Checkbox checked={chosen.has(d.letter)} disabled={d.added} onCheckedChange={() => toggle(d.letter)} aria-label={`Add ${d.letter}:`} />
                      <span className="w-8 font-medium">{d.letter}:\</span>
                      <span className="min-w-0 flex-1 truncate text-muted-foreground">
                        \\{d.host}\{d.share.replaceAll("/", "\\")}
                      </span>
                      {d.added ? (
                        <span className="text-xs text-muted-foreground">Already added</span>
                      ) : r ? (
                        <span className={cn("inline-flex max-w-[45%] items-center gap-1 text-xs", r.ok ? "text-success" : "text-destructive")} title={r.message}>
                          {r.ok ? <Check className="size-3.5 shrink-0" /> : <CircleAlert className="size-3.5 shrink-0" />}
                          <span className="truncate">{r.ok ? "Added" : r.message}</span>
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
            {found.drives.some((d) => !d.added) && (
              <div className="flex flex-col gap-2">
                <span className="font-medium">Login</span>
                <Select value={login} onValueChange={setLogin} options={options} aria-label="Login" />
                {login === "other" && (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <Input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Username" autoComplete="off" />
                    <Input value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" type="password" autoComplete="new-password" />
                  </div>
                )}
              </div>
            )}
          </div>
        )}
        <DialogFooter>
          {found && (
            <Button variant="ghost" onClick={() => setFound(null)}>
              Back
            </Button>
          )}
          {!found ? (
            <Button onClick={() => parse.mutate()} disabled={!text.trim() || parse.isPending}>
              {parse.isPending && <Loader2 className="animate-spin" />} Find the drives
            </Button>
          ) : (
            <Button onClick={() => add.mutate()} disabled={chosen.size === 0 || add.isPending || (login === "other" && !username.trim())}>
              {add.isPending && <Loader2 className="animate-spin" />}
              {add.isPending ? "Testing and adding" : chosen.size === 1 ? "Add 1 drive" : `Add ${chosen.size} drives`}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
