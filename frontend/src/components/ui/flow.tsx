import NumberFlow from "@number-flow/react";

/** A number that rolls to its new value when it changes (the Dashboard's live figures); "—" while unknown. */
export function FlowNumber({ value, decimals = 0, suffix, prefix }: { value: number | null | undefined; decimals?: number; suffix?: string; prefix?: string }) {
  if (value == null || !Number.isFinite(value)) return <>—</>;
  return (
    <NumberFlow
      value={value}
      prefix={prefix}
      suffix={suffix}
      format={{ minimumFractionDigits: decimals, maximumFractionDigits: decimals }}
      willChange
      className="tabular-nums"
    />
  );
}

/** A network speed in bits (lib/throughput.ts `formatBits`), rolling as it changes. */
export function FlowBits({ bytesPerSecond }: { bytesPerSecond: number | null | undefined }) {
  if (bytesPerSecond == null) return <>—</>;
  const bits = bytesPerSecond * 8;
  if (bits <= 0) return <FlowNumber value={0} suffix=" Mbps" />;
  if (bits < 1e6) return <FlowNumber value={Math.max(1, Math.round(bits / 1e3))} suffix=" kbps" />;
  if (bits < 1e9) return <FlowNumber value={bits / 1e6} decimals={bits < 1e7 ? 1 : 0} suffix=" Mbps" />;
  return <FlowNumber value={bits / 1e9} decimals={2} suffix=" Gbps" />;
}
