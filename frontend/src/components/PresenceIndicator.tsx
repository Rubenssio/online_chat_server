import { Box } from "@mui/material";

import type { PresenceStatus } from "../realtime/protocol";

// Shape and text carry the meaning too, not only colour (wireframe: ● online, ◐ AFK, ○ offline).
// Drawn with CSS rather than glyphs, which some fonts lack or render tiny.
const LOOK: Record<PresenceStatus, { label: string; background: string; border: string }> = {
  online: { label: "Online", background: "#2e7d32", border: "#2e7d32" },
  afk: { label: "AFK", background: "linear-gradient(90deg, #ed6c02 50%, transparent 50%)", border: "#ed6c02" },
  offline: { label: "Offline", background: "transparent", border: "#757575" },
};

/** A presence dot followed by its label, e.g. "● Online". `hideLabel` keeps the text for screen readers only. */
export function PresenceIndicator({ status, hideLabel = false }: { status: PresenceStatus; hideLabel?: boolean }) {
  const look = LOOK[status];
  return (
    <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }} data-presence={status}>
      <Box
        component="span"
        aria-hidden="true"
        data-testid="presence-dot"
        sx={{
          width: 10,
          height: 10,
          flexShrink: 0,
          borderRadius: "50%",
          border: `2px solid ${look.border}`,
          background: look.background,
        }}
      />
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
