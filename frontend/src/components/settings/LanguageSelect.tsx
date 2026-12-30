import { Check, ChevronsUpDown } from "lucide-react";
import { useState } from "react";
import { fieldClass } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/menus";
import { isLanguage, LANGUAGES, type LanguageCode } from "@/i18n";
import { Flag } from "@/i18n/flags";
import { cn } from "@/lib/utils";

/** A language with its flag, in its own name (and in English); `appDefault` adds "the app's language" at the top. */
export function LanguageSelect({ id, value, onChange, appDefault }: { id?: string; value: string; onChange: (code: string) => void; appDefault?: LanguageCode }) {
  const [open, setOpen] = useState(false);
  const current = LANGUAGES.find((l) => l.code === value);
  const fallback = appDefault ? LANGUAGES.find((l) => l.code === appDefault) : undefined;
  const choose = (code: string) => {
    onChange(code);
    setOpen(false);
  };
  const shown = current ?? fallback;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button id={id} type="button" role="combobox" aria-expanded={open} className={cn(fieldClass, "flex h-9 w-fit max-w-full min-w-0 items-center gap-2.5 pr-2 pl-3 text-left")}>
          {shown && <Flag code={shown.code} className="h-4 w-6 shrink-0" />}
          <span className="truncate" data-no-translate>
            {shown ? shown.native : value}
          </span>
          {!current && fallback && <span className="truncate text-muted-foreground">(the app's language)</span>}
          <ChevronsUpDown className="ml-auto size-4 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-1.5">
        <ul role="listbox" className="flex flex-col">
          {appDefault && (
            <li>
              <button type="button" role="option" aria-selected={!isLanguage(value)} onClick={() => choose("")} className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-accent">
                <span className="flex-1">The app's language</span>
                <Check className={cn("size-4", isLanguage(value) ? "opacity-0" : "opacity-100")} />
              </button>
            </li>
          )}
          {LANGUAGES.map((l) => (
            <li key={l.code}>
              <button type="button" role="option" aria-selected={l.code === value} onClick={() => choose(l.code)} className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-accent">
                <Flag code={l.code} className="h-4 w-6 shrink-0" />
                <span className="font-medium" data-no-translate>
                  {l.native}
                </span>
                {l.native !== l.name && (
                  <span className="text-muted-foreground" data-no-translate>
                    {l.name}
                  </span>
                )}
                <Check className={cn("ml-auto size-4", l.code === value ? "opacity-100" : "opacity-0")} />
              </button>
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  );
}
