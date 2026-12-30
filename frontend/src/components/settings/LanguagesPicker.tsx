import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useState } from "react";
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/menus";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";

/** Settings > Subtitles > Languages: the languages wanted, in order, as chips; add one by name or code. */
export function LanguagesPicker({ id, value, onChange }: { id?: string; value: string[]; onChange: (codes: string[]) => void }) {
  const [open, setOpen] = useState(false);
  const { data: all = [] } = useQuery({ queryKey: ["subtitles", "languages"], queryFn: () => api<{ code: string; name: string }[]>("/subtitles/languages"), staleTime: Infinity });
  const name = (code: string) => all.find((l) => l.code === code)?.name ?? code;
  return (
    <div id={id} className="flex max-w-lg flex-wrap items-center gap-1.5">
      {value.map((code) => (
        <span key={code} className="inline-flex items-center gap-1 rounded-md bg-muted py-1 pr-1 pl-3 text-sm font-medium">
          {name(code)}
          <span className="text-xs font-normal text-muted-foreground uppercase">{code}</span>
          <button type="button" onClick={() => onChange(value.filter((c) => c !== code))} className="rounded-sm p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground" aria-label={`Remove ${name(code)}`}>
            <X className="size-3.5" />
          </button>
        </span>
      ))}
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button type="button" variant="outline" size="sm">
            <Plus /> Add a language
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-72 p-0">
          <Command>
            <CommandInput placeholder="A language or its code" />
            <CommandList>
              <CommandEmpty>No language matches.</CommandEmpty>
              <CommandGroup>
                {all
                  .filter((l) => !value.includes(l.code))
                  .map((l) => (
                    <CommandItem
                      key={l.code}
                      value={`${l.name} ${l.code}`}
                      onSelect={() => {
                        onChange([...value, l.code]);
                        setOpen(false);
                      }}
                    >
                      {l.name}
                      <span className="ml-auto text-xs text-muted-foreground uppercase">{l.code}</span>
                    </CommandItem>
                  ))}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
    </div>
  );
}
