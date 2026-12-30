import { Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import type { MediaType } from "@/lib/types";

/** The Movies / TV switch on every page that shows one media type at a time. */
export function MediaTabs({ value, onChange, className }: { value: MediaType; onChange: (v: MediaType) => void; className?: string }) {
  return (
    <Tabs value={value} onValueChange={(v) => onChange(v as MediaType)}>
      <TabsList className={className}>
        <TabsTrigger value="movie">Movies</TabsTrigger>
        <TabsTrigger value="tv">TV</TabsTrigger>
      </TabsList>
    </Tabs>
  );
}
