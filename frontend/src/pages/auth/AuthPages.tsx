import { useMutation } from "@tanstack/react-query";
import { Check, Loader2, Lock } from "lucide-react";
import { type ComponentProps, type FormEvent, type ReactNode, useState } from "react";
import { Navigate, useNavigate } from "react-router";
import { Logo } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useAuthStatus, useLogin, useSetup } from "@/lib/auth";
import { ConnectJellyfinForm, JellyfinMark } from "@/pages/settings/JellyfinSettings";
import { useLinkPlex } from "@/pages/settings/PlexSettings";
import { cn } from "@/lib/utils";

function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <div className="relative flex min-h-dvh items-center justify-center px-4 py-12">
      <div className="relative w-full max-w-sm">
        <Logo className="mb-8 justify-center" />
        <div className="rounded-2xl border bg-card p-6 sm:p-7">{children}</div>
      </div>
    </div>
  );
}

function Field({ id, label, ...props }: { id: string; label: string } & ComponentProps<typeof Input>) {
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} {...props} />
    </div>
  );
}

function PlexMark() {
  return (
    <svg viewBox="0 0 24 24" className="size-4" aria-hidden>
      <path fill="currentColor" d="M4 2h6l7 10-7 10H4l7-10z" />
    </svg>
  );
}

/** The admin's sign-in: Mastarr is the server owner's, so nobody else signs in (their requests come from their Plex
 * watchlists). */
export function LoginPage() {
  const status = useAuthStatus();
  const login = useLogin();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  if (status.data?.setup_required) return <Navigate to="/setup" replace />;
  if (status.data?.authenticated) return <Navigate to="/" replace />;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    login.mutate({ username, password }, { onSuccess: () => navigate("/", { replace: true }) });
  };

  return (
    <AuthFrame>
      <h1 className="text-xl font-medium">Sign In</h1>
      <form className="mt-6 flex flex-col gap-4" onSubmit={submit}>
        <Field id="username" label="Username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
        <Field id="password" label="Password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        {login.error && <p className="text-sm font-medium text-destructive">{errorMessage(login.error)}</p>}
        <Button type="submit" size="lg" disabled={login.isPending} className="mt-1 self-center">
          {login.isPending ? <Loader2 className="animate-spin" /> : <Lock />}
          Sign in
        </Button>
      </form>
    </AuthFrame>
  );
}

type ServerChoice = "plex" | "jellyfin" | "both";

const SERVER_CHOICES: { value: ServerChoice; label: string; mark: ReactNode }[] = [
  { value: "plex", label: "Plex", mark: <PlexMark /> },
  { value: "jellyfin", label: "Jellyfin", mark: <JellyfinMark /> },
  { value: "both", label: "Plex and Jellyfin", mark: <span className="flex gap-1"><PlexMark /><JellyfinMark /></span> },
];

/** Setup's second step: which media servers Mastarr works with (Settings > General keeps the choice). */
function ChooseServers({ onChosen }: { onChosen: (choice: ServerChoice) => void }) {
  const [choice, setChoice] = useState<ServerChoice>("plex");
  const save = useMutation({
    mutationFn: () => api("/settings/general", { method: "PUT", body: { use_plex: choice !== "jellyfin", use_jellyfin: choice !== "plex" } }),
    onSuccess: () => onChosen(choice),
  });
  return (
    <>
      <h1 className="text-xl font-medium">Your Media Server</h1>
      <div className="mt-6 flex flex-col gap-2" role="radiogroup" aria-label="Media server">
        {SERVER_CHOICES.map((c) => (
          <button
            key={c.value}
            type="button"
            role="radio"
            aria-checked={choice === c.value}
            onClick={() => setChoice(c.value)}
            className={cn(
              "flex items-center gap-3 rounded-xl border px-4 py-3 text-left text-sm font-medium transition-colors",
              choice === c.value ? "border-action bg-action/10 text-foreground" : "hover:bg-accent",
            )}
          >
            <span className={cn("flex size-8 items-center justify-center rounded-full", choice === c.value ? "bg-action text-white" : "bg-muted text-muted-foreground")}>{c.mark}</span>
            {c.label}
            {choice === c.value && <Check className="ml-auto size-4 text-primary" strokeWidth={3} />}
          </button>
        ))}
      </div>
      {save.error && <p className="mt-3 text-sm font-medium text-destructive">{errorMessage(save.error)}</p>}
      <Button size="lg" className="mx-auto mt-5 flex" onClick={() => save.mutate()} disabled={save.isPending}>
        {save.isPending && <Loader2 className="animate-spin" />} Continue
      </Button>
    </>
  );
}

/** Link the admin to Plex (spec: "then link that admin to a Plex account ... and select the Plex server"). */
function ConnectPlex({ onDone, onSkip }: { onDone: () => void; onSkip: () => void }) {
  const link = useLinkPlex(onDone);
  return (
    <>
      <h1 className="text-xl font-medium">Connect Plex</h1>
      <Button size="lg" className="mx-auto mt-6 flex bg-[#e5a00d] text-black hover:bg-[#f0b429]" onClick={link.start} disabled={link.pending}>
        {link.pending ? <Loader2 className="animate-spin" /> : <PlexMark />} Sign in with Plex
      </Button>
      <Button variant="ghost" className="mx-auto mt-2 flex" onClick={onSkip}>
        Do this later
      </Button>
    </>
  );
}

/** Connect Jellyfin with an administrator's login: Mastarr makes its own API key and links the admin's account. */
function ConnectJellyfin({ onDone, onSkip }: { onDone: () => void; onSkip: () => void }) {
  return (
    <>
      <h1 className="mb-6 text-xl font-medium">Connect Jellyfin</h1>
      <ConnectJellyfinForm onConnected={onDone} />
      <Button variant="ghost" className="mx-auto mt-2 flex" onClick={onSkip}>
        Do this later
      </Button>
    </>
  );
}

export function SetupPage() {
  const status = useAuthStatus();
  const setup = useSetup();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [step, setStep] = useState(0);
  const [servers, setServers] = useState<ServerChoice>("plex");

  if (status.data && !status.data.setup_required && step === 0) return <Navigate to="/" replace />;

  const connects = [...(servers !== "jellyfin" ? (["plex"] as const) : []), ...(servers !== "plex" ? (["jellyfin"] as const) : [])];
  const steps = ["Admin Account", "Media Server", ...connects.map((c) => (c === "plex" ? "Plex" : "Jellyfin"))];
  const current = step >= 2 ? connects[step - 2] : null;
  // after the last server: its settings, to choose libraries (Plex: the server too)
  const next = () => (step - 2 < connects.length - 1 ? setStep(step + 1) : navigate(connects[0] === "plex" ? "/settings/plex" : "/settings/jellyfin", { replace: true }));

  const mismatch = confirm.length > 0 && confirm !== password;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (password !== confirm) return;
    setup.mutate({ username, password }, { onSuccess: () => setStep(1) });
  };

  return (
    <AuthFrame>
      <ol className="mb-6 flex items-center gap-2">
        {steps.map((label, i) => (
          <li key={label} className={cn("relative flex items-center gap-2", i === step ? "min-w-0 flex-[2]" : "flex-1")}>
            <span
              className={cn(
                "flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-medium",
                i < step ? "bg-primary text-primary-foreground" : i === step ? "bg-primary/15 text-primary ring-1 ring-primary/40" : "bg-muted text-muted-foreground",
              )}
            >
              {i < step ? <Check className="size-3.5" strokeWidth={3} /> : i + 1}
            </span>
            <span className={cn("truncate text-xs font-medium", i === step ? "text-foreground" : "sr-only")}>{label}</span>
            {i < steps.length - 1 && <span className="h-px min-w-2 flex-1 bg-border" />}
          </li>
        ))}
      </ol>

      {step === 0 ? (
        <>
          <h1 className="text-xl font-medium">Welcome to Mastarr</h1>
          <form className="mt-6 flex flex-col gap-4" onSubmit={submit}>
            <Field id="username" label="Username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
            <Field id="password" label="Password" type="password" autoComplete="new-password" minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} required />
            <Field
              id="confirm"
              label="Confirm password"
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              aria-invalid={mismatch}
              required
            />
            <p className={cn("text-xs", mismatch ? "font-medium text-destructive" : "text-muted-foreground")}>
              {mismatch ? "Passwords don't match." : "At least 8 characters."}
            </p>
            {setup.error && <p className="text-sm font-medium text-destructive">{errorMessage(setup.error)}</p>}
            <Button type="submit" size="lg" disabled={setup.isPending || mismatch} className="self-center">
              {setup.isPending && <Loader2 className="animate-spin" />}
              Create account
            </Button>
          </form>
        </>
      ) : step === 1 ? (
        <ChooseServers
          onChosen={(choice) => {
            setServers(choice);
            setStep(2);
          }}
        />
      ) : current === "plex" ? (
        <ConnectPlex onDone={next} onSkip={next} />
      ) : (
        <ConnectJellyfin onDone={next} onSkip={next} />
      )}
    </AuthFrame>
  );
}
