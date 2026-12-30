import { Check, ChevronDown } from "lucide-react";
import { Select as SelectPrimitive, Tabs as TabsPrimitive } from "radix-ui";
import type * as React from "react";
import { fieldClass } from "@/components/ui/input";
import { cn } from "@/lib/utils";

// Radix reserves "" for "nothing selected" and throws on an item with that value, so an option
// whose value is "" (a "Default"/"Any" choice) goes through a stand-in.
const EMPTY = "__empty__";
const toRadix = (value: string) => (value === "" ? EMPTY : value);

/** Simple value/label select built on Radix Select. Options with a `group` are listed under that heading (consecutive
 * options of one group form it). It's as wide as the chosen option, never wider than its container; `w-full`
 * stretches it to the container, for columns of controls. */
export function Select({
  value,
  onValueChange,
  options,
  placeholder,
  className,
  id,
  "aria-label": ariaLabel,
  disabled,
}: {
  value: string;
  onValueChange: (value: string) => void;
  options: { value: string; label: string; group?: string }[];
  placeholder?: string;
  className?: string;
  id?: string;
  "aria-label"?: string;
  disabled?: boolean;
}) {
  return (
    <SelectPrimitive.Root value={options.some((o) => o.value === "") ? toRadix(value) : value} onValueChange={(v) => onValueChange(v === EMPTY ? "" : v)} disabled={disabled}>
      <SelectPrimitive.Trigger
        id={id}
        aria-label={ariaLabel}
        className={cn(
          "flex h-9 w-fit max-w-full min-w-0 items-center justify-between gap-1.5 pr-2 pl-3 data-[placeholder]:text-muted-foreground",
          fieldClass,
          className,
        )}
      >
        <span className="min-w-0 flex-1 truncate text-left">
          <SelectPrimitive.Value placeholder={placeholder} />
        </span>
        <SelectPrimitive.Icon className="shrink-0">
          <ChevronDown className="size-4 opacity-60" />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>
      <SelectPrimitive.Portal>
        <SelectPrimitive.Content
          position="popper"
          sideOffset={6}
          className="z-50 max-h-72 max-w-[var(--radix-select-content-available-width)] min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-xl border bg-popover text-popover-foreground data-[state=open]:animate-in data-[state=open]:fade-in-0"
        >
          <SelectPrimitive.Viewport className="p-1.5">
            {grouped(options).map(({ group, items }, i) =>
              group ? (
                <SelectPrimitive.Group key={`${group}-${i}`}>
                  <SelectPrimitive.Label className="px-2.5 pt-2 pb-1 text-xs font-medium text-muted-foreground">{group}</SelectPrimitive.Label>
                  {items.map(item)}
                </SelectPrimitive.Group>
              ) : (
                items.map(item)
              ),
            )}
          </SelectPrimitive.Viewport>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
  );
}

function item(o: { value: string; label: string }) {
  return (
    <SelectPrimitive.Item
      key={o.value}
      value={toRadix(o.value)}
      className="relative flex cursor-default items-center rounded-lg py-1.5 pr-8 pl-2.5 text-sm [overflow-wrap:anywhere] outline-none select-none data-[highlighted]:bg-accent"
    >
      <SelectPrimitive.ItemText>{o.label}</SelectPrimitive.ItemText>
      <span className="absolute right-2 flex size-4 items-center justify-center">
        <SelectPrimitive.ItemIndicator>
          <Check className="size-4 text-primary" />
        </SelectPrimitive.ItemIndicator>
      </span>
    </SelectPrimitive.Item>
  );
}

function grouped<T extends { group?: string }>(options: T[]): { group?: string; items: T[] }[] {
  const out: { group?: string; items: T[] }[] = [];
  for (const o of options) {
    const last = out[out.length - 1];
    if (last && last.group === o.group) last.items.push(o);
    else out.push({ group: o.group, items: [o] });
  }
  return out;
}

export const Tabs = TabsPrimitive.Root;

export function TabsList({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.List>) {
  return <TabsPrimitive.List className={cn("inline-flex min-h-9 max-w-full flex-wrap items-center gap-0.5 rounded-lg bg-muted p-1", className)} {...props} />;
}

export function TabsTrigger({ className, ...props }: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        "inline-flex h-7 items-center justify-center gap-1.5 rounded-sm px-3 text-[13px] whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground data-[state=active]:bg-thumb data-[state=active]:font-medium data-[state=active]:text-foreground",
        className,
      )}
      {...props}
    />
  );
}

export const TabsContent = TabsPrimitive.Content;
