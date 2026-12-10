import { Box } from "@mui/material";

import type { PresenceStatus } from "../realtime/protocol";

// Shape and text carry the meaning too, not only colour (wireframe: ● online, ◐ AFK, ○ offline).
const LOOK: Record<PresenceStatus, { symbol: string; label: string; color: string }> = {
  online: { symbol: "●", label: "Online", color: "success.main" },
  afk: { symbol: "◐", label: "AFK", color: "warning.main" },
  offline: { symbol: "○", label: "Offline", color: "text.disabled" },
};

/** A presence dot followed by its label, e.g. "● Online". `hideLabel` keeps the text for screen readers only. */
export function PresenceIndicator({ status, hideLabel = false }: { status: PresenceStatus; hideLabel?: boolean }) {
  const look = LOOK[status];
  return (
    <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.5 }} data-presence={status}>
      <Box component="span" aria-hidden="true" sx={{ color: look.color, lineHeight: 1 }}>
        {look.symbol}
      </Box>
      <Box component="span" sx={hideLabel ? visuallyHidden : undefined}>
        {look.label}
      </Box>
    </Box>
  );
}

const visuallyHidden = {
  position: "absolute",
  width: 1,
  height: 1,
  overflow: "hidden",
  clip: "rect(0 0 0 0)",
  whiteSpace: "nowrap",
} as const;
