import { Check, ChevronsUpDown, LocateFixed } from "lucide-react";
import { useMemo, useState } from "react";
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { fieldClass } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/menus";
import { cn } from "@/lib/utils";

/** Settings > General > Time zone: each time zone once, by its name ("Eastern Time") and its offset from UTC today, in
 * offset order. The IANA zones sharing a name and the same hours are one entry, stored as a representative zone; the
 * cities stay searchable without being listed. */
interface Zone {
  id: string; // the IANA zone stored when this is chosen
  ids: string[]; // every IANA zone it stands for
  name: string;
  minutes: number; // offset from UTC now
  offset: string; // "UTC−05:00"
}

// The zone stored for a group holding one of these (else the first of its zones in order)
const PREFERRED = [
  "UTC", "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu",
  "America/Halifax", "America/St_Johns", "America/Sao_Paulo", "America/Argentina/Buenos_Aires", "America/Mexico_City", "Europe/London", "Europe/Paris",
  "Europe/Athens", "Europe/Moscow", "Africa/Lagos", "Africa/Johannesburg", "Africa/Nairobi", "Asia/Dubai", "Asia/Kolkata", "Asia/Calcutta", "Asia/Shanghai",
  "Asia/Tokyo", "Asia/Seoul", "Asia/Singapore", "Australia/Sydney", "Australia/Brisbane", "Australia/Perth", "Australia/Adelaide", "Pacific/Auckland",
];

function zoneName(zone: string, style: "longGeneric" | "longOffset", date: Date): string {
  try {
    return new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: style }).formatToParts(date).find((p) => p.type === "timeZoneName")?.value ?? "";
  } catch {
    return "";
  }
}

function offsetMinutes(zone: string, date: Date): number {
  const match = /GMT([+-])(\d{2}):(\d{2})/.exec(zoneName(zone, "longOffset", date));
  return match ? (match[1] === "-" ? -1 : 1) * (Number(match[2]) * 60 + Number(match[3])) : 0;
}

function formatOffset(minutes: number): string {
  const sign = minutes < 0 ? "−" : "+";
  const abs = Math.abs(minutes);
  return `UTC${sign}${String(Math.floor(abs / 60)).padStart(2, "0")}:${String(abs % 60).padStart(2, "0")}`;
}

function zones(): Zone[] {
  const ids: string[] = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : ["UTC"];
  const all = ids.includes("UTC") ? ids : ["UTC", ...ids];
  const now = new Date();
  const jan = new Date(Date.UTC(now.getUTCFullYear(), 0, 15));
  const jul = new Date(Date.UTC(now.getUTCFullYear(), 6, 15));
  const groups = new Map<string, { name: string; rule: string; ids: string[]; places: string[] }>();
  const places: { id: string; name: string; rule: string }[] = [];
  for (const id of all) {
    const name = id === "UTC" ? "Coordinated Universal Time" : zoneName(id, "longGeneric", now);
    const rule = `${offsetMinutes(id, jan)}|${offsetMinutes(id, jul)}`; // the same hours all year
    const city = id.split("/").pop()!.replace(/_/g, " ");
    if (id !== "UTC" && name.includes(city) && !name.endsWith("Standard Time")) {
      places.push({ id, name, rule }); // a name made from the place itself (an island, a station)
      continue;
    }
    const key = `${name}|${rule}`;
    const group = groups.get(key) ?? { name, rule, ids: [], places: [] };
    group.ids.push(id);
    groups.set(key, group);
  }
  // A place joins the biggest zone keeping the same hours; one with hours of its own keeps its name
  for (const place of places) {
    const same = [...groups.values()].filter((g) => g.rule === place.rule && g.ids.length > 0).sort((a, b) => b.ids.length - a.ids.length)[0];
    if (same) same.places.push(place.id);
    else groups.set(`${place.name}|${place.rule}`, { name: place.name, rule: place.rule, ids: [place.id], places: [] });
  }
  return [...groups.values()]
    .map((g) => {
      const id = PREFERRED.find((z) => g.ids.includes(z)) ?? [...g.ids].sort()[0];
      const minutes = offsetMinutes(id, now);
      return { id, ids: [...g.ids, ...g.places], name: g.name, minutes, offset: formatOffset(minutes) };
    })
    .sort((a, b) => a.minutes - b.minutes || a.name.localeCompare(b.name));
}

function canonical(zone: string): string {
  try {
    return new Intl.DateTimeFormat("en-US", { timeZone: zone }).resolvedOptions().timeZone;
  } catch {
    return zone;
  }
}

function find(list: Zone[], zone: string): Zone | undefined {
  if (!zone) return undefined;
  return list.find((z) => z.ids.includes(zone)) ?? list.find((z) => z.ids.includes(canonical(zone)));
}

export function TimezoneSelect({ id, value, onChange }: { id?: string; value: string; onChange: (zone: string) => void }) {
  const [open, setOpen] = useState(false);
  const list = useMemo(zones, []);
  const current = find(list, value);
  const here = useMemo(() => find(list, Intl.DateTimeFormat().resolvedOptions().timeZone), [list]);
  const label = (z: Zone) => `(${z.offset}) ${z.name}`;
  const choose = (zone: string) => {
    onChange(zone);
    setOpen(false);
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button id={id} type="button" role="combobox" aria-expanded={open} className={cn(fieldClass, "flex h-9 w-fit max-w-full min-w-0 items-center justify-between gap-2 pr-2 pl-3 text-left")}>
          <span className="truncate">{current ? label(current) : value || "Choose a time zone"}</span>
          <ChevronsUpDown className="size-4 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(32rem,calc(100vw-2rem))] p-0">
        <Command>
          <CommandInput placeholder="Search a time zone, a city or an offset" />
          <CommandList>
            <CommandEmpty>No time zone matches.</CommandEmpty>
            {here && here !== current && (
              <CommandGroup>
                <CommandItem value={`this computer ${here.name}`} onSelect={() => choose(here.id)}>
                  <LocateFixed /> Use this computer's: {here.name}
                </CommandItem>
              </CommandGroup>
            )}
            <CommandGroup>
              {list.map((z) => (
                <CommandItem key={z.id} value={`${z.name} ${z.offset} ${z.ids.join(" ").replace(/_/g, " ")}`} onSelect={() => choose(z.id)}>
                  <span className="w-[5.6rem] shrink-0 text-muted-foreground tabular-nums">{z.offset}</span>
                  <span className="truncate font-medium">{z.name}</span>
                  <Check className={cn("ml-auto shrink-0", z === current ? "opacity-100" : "opacity-0")} />
                </CommandItem>
              ))}
            </CommandGroup>
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}
