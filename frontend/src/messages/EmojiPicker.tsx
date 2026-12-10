import { useState } from "react";

import { Box, IconButton, Popover, Tooltip } from "@mui/material";

// A small fixed set; any other emoji can still be typed or pasted (the server accepts all of Unicode).
const EMOJI: [string, string][] = [
  ["😀", "grinning face"],
  ["😂", "face with tears of joy"],
  ["🙂", "slightly smiling face"],
  ["😉", "winking face"],
  ["😍", "smiling face with heart-eyes"],
  ["🤔", "thinking face"],
  ["😅", "grinning face with sweat"],
  ["😢", "crying face"],
  ["😮", "face with open mouth"],
  ["😡", "pouting face"],
  ["👍", "thumbs up"],
  ["👎", "thumbs down"],
  ["👏", "clapping hands"],
  ["🙏", "folded hands"],
  ["👋", "waving hand"],
  ["💪", "flexed biceps"],
  ["❤️", "red heart"],
  ["🔥", "fire"],
  ["🎉", "party popper"],
  ["✅", "check mark button"],
  ["❌", "cross mark"],
  ["⭐", "star"],
  ["☕", "hot beverage"],
  ["🚀", "rocket"],
];

/** Emoji button for the composer (4.3). Inserts the chosen emoji at the cursor. */
export function EmojiPicker({ onPick }: { onPick: (emoji: string) => void }) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  return (
    <>
      <Tooltip title="Insert emoji">
        <IconButton aria-label="Insert emoji" aria-haspopup="dialog" onClick={(event) => setAnchor(event.currentTarget)}>
          <Box component="span" aria-hidden sx={{ fontSize: "1.25rem", lineHeight: 1 }}>
            😊
          </Box>
        </IconButton>
      </Tooltip>
      <Popover
        open={anchor !== null}
        anchorEl={anchor}
        onClose={() => setAnchor(null)}
        anchorOrigin={{ vertical: "top", horizontal: "left" }}
        transformOrigin={{ vertical: "bottom", horizontal: "left" }}
        slotProps={{ paper: { role: "dialog", "aria-label": "Emoji" } }}
      >
        <Box sx={{ display: "grid", gridTemplateColumns: "repeat(6, 1fr)", p: 1 }}>
          {EMOJI.map(([emoji, name]) => (
            <IconButton
              key={name}
              aria-label={name}
              onClick={() => {
                setAnchor(null);
                onPick(emoji);
              }}
            >
              <Box component="span" aria-hidden sx={{ fontSize: "1.25rem", lineHeight: 1, width: "1.5rem" }}>
                {emoji}
              </Box>
            </IconButton>
          ))}
        </Box>
      </Popover>
    </>
  );
}
