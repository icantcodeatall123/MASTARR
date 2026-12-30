import { useMutation } from "@tanstack/react-query";
import { KeyRound, Loader2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, CardHeader, CardTitle, Label, UserAvatar } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { LanguageSelect } from "@/components/settings/LanguageSelect";
import { isLanguage } from "@/i18n";
import { useAuthStatus, useCurrentUser } from "@/lib/auth";
import { usePreference } from "@/lib/preferences";
import { relativeTime } from "@/lib/utils";

function ChangePassword() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const change = useMutation({
    mutationFn: () => api("/auth/me/password", { body: { current_password: current, new_password: next } }),
    onSuccess: () => {
      setCurrent("");
      setNext("");
      toast.success("Password changed");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    change.mutate();
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle>Password</CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="flex max-w-sm flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="current">Current password</Label>
            <Input id="current" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="next">New password</Label>
            <Input id="next" type="password" autoComplete="new-password" minLength={8} value={next} onChange={(e) => setNext(e.target.value)} required />
          </div>
          <Button type="submit" className="w-fit" disabled={change.isPending}>
            {change.isPending ? <Loader2 className="animate-spin" /> : <KeyRound />}
            Change password
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

export function ProfilePage() {
  const user = useCurrentUser();
  return (
    <>
      <PageHeader title="Profile" />
      <Card className="mb-6">
        <CardContent className="flex flex-wrap items-center gap-4">
          <UserAvatar name={user.name} src={user.avatar} className="size-14 text-base" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-lg font-medium">{user.name}</span>
              <Badge>{user.is_admin ? "Admin" : "User"}</Badge>
            </div>
            <div className="text-sm text-muted-foreground">
              {user.plex_linked ? `Plex: ${user.plex_username}` : "No Plex account linked"} · Member since {relativeTime(user.created_at).toLowerCase()}
            </div>
          </div>
        </CardContent>
      </Card>
      <LanguageCard />
      {user.user_type === "local" && <ChangePassword />}
    </>
  );
}

/** The person's own language (else the app's, Settings > General). */
function LanguageCard() {
  const { data } = useAuthStatus();
  const [mine, setMine] = usePreference<string>("language", "", (v): v is string => typeof v === "string");
  return (
    <Card className="mb-6">
      <CardContent className="grid grid-cols-1 gap-2 sm:grid-cols-[220px_minmax(0,1fr)] sm:items-center sm:gap-6">
        <Label htmlFor="profile-language">Language</Label>
        <LanguageSelect id="profile-language" value={mine} onChange={setMine} appDefault={isLanguage(data?.language) ? data.language : "en"} />
      </CardContent>
    </Card>
  );
}
