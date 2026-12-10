import { Box } from "@mui/material";

import { formatUnread } from "../api/unread";

const VISUALLY_HIDDEN = {
  position: "absolute",
  width: 1,
  height: 1,
  overflow: "hidden",
  clip: "rect(0 0 0 0)",
  whiteSpace: "nowrap",
} as const;

/**
 * Unread count next to a room or contact name (2.7.1, 4.4). Renders nothing at 0. Screen readers hear
 * "3 unread" as part of the link's name.
 */
export function UnreadBadge({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <Box
      component="span"
      data-testid="unread-badge"
      sx={{
        ml: 1,
        px: 0.75,
        minWidth: 22,
        borderRadius: 11,
        bgcolor: "primary.main",
        color: "primary.contrastText",
        fontSize: "0.75rem",
        fontWeight: 600,
        lineHeight: "20px",
        textAlign: "center",
        flexShrink: 0,
        alignSelf: "center", // flex parents such as the accordion header would stretch it
      }}
    >
      {formatUnread(count)}
      <Box component="span" sx={VISUALLY_HIDDEN}>
        {" "}
        unread
      </Box>
    </Box>
  );
}
