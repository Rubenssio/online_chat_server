import { FormControl, FormControlLabel, FormLabel, Radio, RadioGroup, Stack, TextField } from "@mui/material";

import type { Visibility } from "../api/rooms";

export type RoomFields = { name: string; description: string; visibility: Visibility };

/** Client-side check matching the server rules (docs/api.md M03); the server has the final word. */
// eslint-disable-next-line react-refresh/only-export-components -- the check belongs with its form
export function roomFieldsError(fields: RoomFields): string | null {
  const name = fields.name.trim();
  if (name.length < 3 || name.length > 64) return "Room name must be 3 to 64 characters.";
  if (fields.description.trim().length > 500) return "Description must be at most 500 characters.";
  return null;
}

/** Name, description and visibility fields, shared by "Create room" and the Settings tab. */
export function RoomForm({ fields, onChange }: { fields: RoomFields; onChange: (fields: RoomFields) => void }) {
  return (
    <Stack spacing={2} sx={{ mt: 1 }}>
      <TextField
        label="Room name"
        value={fields.name}
        onChange={(e) => onChange({ ...fields, name: e.target.value })}
        required
        slotProps={{ htmlInput: { maxLength: 64 } }}
      />
      <TextField
        label="Description"
        value={fields.description}
        onChange={(e) => onChange({ ...fields, description: e.target.value })}
        multiline
        minRows={2}
        slotProps={{ htmlInput: { maxLength: 500 } }}
      />
      <FormControl>
        <FormLabel id="visibility-label">Visibility</FormLabel>
        <RadioGroup
          row
          aria-labelledby="visibility-label"
          value={fields.visibility}
          onChange={(e) => onChange({ ...fields, visibility: e.target.value === "private" ? "private" : "public" })}
        >
          <FormControlLabel value="public" control={<Radio />} label="Public" />
          <FormControlLabel value="private" control={<Radio />} label="Private" />
        </RadioGroup>
      </FormControl>
    </Stack>
  );
}
