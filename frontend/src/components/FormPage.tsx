import type { FormEvent, ReactNode } from "react";

import { Alert, Box, Paper, Typography } from "@mui/material";

type Props = {
  title: string;
  onSubmit: () => void;
  error?: string | null;
  children: ReactNode;
  /** The page's own heading by default; a form inside a larger page passes "h2". */
  heading?: "h1" | "h2";
};

/** A centred card with a titled form. Errors are announced (role="alert"). */
export function FormPage({ title, onSubmit, error, children, heading = "h1" }: Props) {
  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    onSubmit();
  }
  return (
    <Paper sx={{ p: 3, maxWidth: 440, mx: "auto", mt: 4 }}>
      <Typography variant="h5" component={heading} gutterBottom>
        {title}
      </Typography>
      <Box component="form" noValidate onSubmit={handleSubmit} aria-label={title}>
        {error && (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        {children}
      </Box>
    </Paper>
  );
}
