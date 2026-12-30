import { Fragment, useMemo } from "react";
import { Link } from "react-router";
import { Select } from "@/components/ui/select";

/** The Movies and TV pages' Genre picker: the genres the library's titles have, each with how many have it. The
 * choice lives in `?genre=`, so a title's genre links open the library filtered to it. */
export function GenreSelect({ items, value, onChange }: { items: { genres: string[] }[]; value: string | null; onChange: (genre: string | null) => void }) {
  const options = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of items) for (const g of item.genres) counts.set(g, (counts.get(g) ?? 0) + 1);
    if (value && !counts.has(value)) counts.set(value, 0);
    const genres = [...counts].sort(([a], [b]) => a.localeCompare(b));
    return [{ value: "all", label: "All genres" }, ...genres.map(([g, n]) => ({ value: g, label: `${g} (${n.toLocaleString()})` }))];
  }, [items, value]);
  return <Select aria-label="Genre" value={value ?? "all"} onValueChange={(v) => onChange(v === "all" ? null : v)} options={options} className="h-8" />;
}

/** A title's genres, each opening its library (Movies or TV) showing that genre. */
export function GenreLinks({ genres, library }: { genres: string[]; library: "/movies" | "/tv" }) {
  return (
    <>
      {genres.map((g, i) => (
        <Fragment key={g}>
          {i > 0 && ", "}
          <Link to={`${library}?genre=${encodeURIComponent(g)}`} className="hover:text-primary hover:underline">
            {g}
          </Link>
        </Fragment>
      ))}
    </>
  );
}

/** Whether a title has the chosen genre (none chosen: every title). */
export function hasGenre(item: { genres: string[] }, genre: string | null): boolean {
  return !genre || item.genres.includes(genre);
}
