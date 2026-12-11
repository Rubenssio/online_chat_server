import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { CssBaseline, ThemeProvider, createTheme } from "@mui/material";

import { App } from "./App";
import { AuthProvider } from "./auth/AuthContext";

// Focus must be easy to see (keyboard use): a white ring inside a dark blue one shows on the blue top bar and
// on white paper alike. MUI's default for buttons is only a faint ripple.
const FOCUS_RING = "0 0 0 2px #fff, 0 0 0 4px #0d47a1";
const theme = createTheme({
  components: {
    // No transition: the ring appears at once (MUI fades box-shadow in over 250 ms otherwise).
    MuiButtonBase: { styleOverrides: { root: { "&.Mui-focusVisible": { boxShadow: FOCUS_RING, transition: "none" } } } },
    MuiLink: { styleOverrides: { root: { "&:focus-visible": { outline: "none", boxShadow: FOCUS_RING, borderRadius: 2 } } } },
    MuiOutlinedInput: { styleOverrides: { root: { "&.Mui-focused": { boxShadow: "0 0 0 3px rgba(25, 118, 210, 0.35)" } } } },
  },
});
const root = document.getElementById("root");
if (!root) throw new Error("#root element missing from index.html");

createRoot(root).render(
  <StrictMode>
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </ThemeProvider>
  </StrictMode>,
);
