import { Component, type ReactNode } from "react";

import { Alert, Button, Paper } from "@mui/material";

type Props = {
  children: ReactNode;
  /** When this changes (the user navigated), a failed page gets another chance. */
  resetKey?: string;
};
type State = { failed: boolean };

/**
 * Catches a page that failed to load or render, e.g. a lazy page file that is gone after a new release
 * while this tab was open. Offers a reload instead of a blank screen.
 */
export class PageErrorBoundary extends Component<Props, State> {
  override state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  override componentDidUpdate(previous: Props) {
    // Only after an error: a `key` would remount every page (and its layout) on every navigation.
    if (this.state.failed && previous.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }

  override render() {
    if (!this.state.failed) return this.props.children;
    return (
      <Paper sx={{ p: 3, mt: 4, maxWidth: 560, mx: "auto" }}>
        <Alert severity="error" role="alert" sx={{ mb: 2 }}>
          This page could not be loaded. The app may have been updated.
        </Alert>
        <Button variant="contained" onClick={() => window.location.reload()}>
          Reload
        </Button>
      </Paper>
    );
  }
}
