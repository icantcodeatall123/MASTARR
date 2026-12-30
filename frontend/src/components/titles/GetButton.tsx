import { Download, Loader2, Plus, Send } from "lucide-react";
import { Button } from "@/components/ui/button";

/** Get (straight into the library, for whoever may) or Request (waiting for approval): one button for it everywhere, so
 * it looks the same on a title page, under Similar and in the request dialog. `more`: a series' seasons beyond the ones
 * already there or asked for. */
export function GetButton({
  direct,
  more = false,
  pending = false,
  disabled = false,
  className,
  onClick,
}: {
  direct: boolean;
  more?: boolean;
  pending?: boolean;
  disabled?: boolean;
  className?: string;
  onClick: () => void;
}) {
  return (
    <Button className={className} disabled={pending || disabled} onClick={onClick}>
      {pending ? <Loader2 className="animate-spin" /> : more ? <Plus /> : direct ? <Download /> : <Send />}
      {more ? (direct ? "Get more" : "Request more") : direct ? "Get" : "Request"}
    </Button>
  );
}
