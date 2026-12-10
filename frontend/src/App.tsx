import { AppBar, Container, Paper, Toolbar, Typography } from "@mui/material";

import { HealthStatus } from "./components/HealthStatus";

export function App() {
  return (
    <>
      <AppBar position="static">
        <Toolbar>
          <Typography variant="h6" component="h1">
            Online Chat
          </Typography>
        </Toolbar>
      </AppBar>
      <Container component="main" maxWidth="sm" sx={{ mt: 4 }}>
        <Paper sx={{ p: 3 }}>
          <Typography variant="h5" component="h2" gutterBottom>
            System status
          </Typography>
          <HealthStatus />
        </Paper>
      </Container>
    </>
  );
}
