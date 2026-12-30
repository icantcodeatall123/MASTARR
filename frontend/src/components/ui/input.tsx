import type * as React from "react";
import { cn } from "@/lib/utils";

/** Inputs, selects and text areas share this look: 11px corners, a quiet border, a soft blue ring on focus. */
export const fieldClass =
  "rounded-lg border border-input bg-card text-sm transition-[border-color,box-shadow] outline-none placeholder:text-muted-foreground selection:bg-primary/25 dark:bg-white/5 focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/25 focus-visible:outline-none aria-invalid:border-destructive aria-invalid:ring-destructive/20 disabled:cursor-not-allowed disabled:opacity-50";

/** As wide as its container, but a number box is sized for a number (`w-full` stretches it, for columns of controls). */
function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "flex h-9 w-full min-w-0 px-3 py-1",
        type === "number" && "w-28 tabular-nums",
        fieldClass,
        "file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
