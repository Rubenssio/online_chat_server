// Client-side checks mirroring the server rules in docs/api.md. The server stays the authority.

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const USERNAME_RE = /^[A-Za-z0-9_.-]{3,32}$/;

export function validateEmail(value: string): string | undefined {
  const email = value.trim();
  if (!email) return "Enter your email.";
  if (email.length > 254 || !EMAIL_RE.test(email)) return "Enter a valid email address.";
  return undefined;
}

export function validateUsername(value: string): string | undefined {
  if (!USERNAME_RE.test(value)) return "Use 3-32 characters: letters, digits, _ . -";
  return undefined;
}

export function validatePassword(value: string): string | undefined {
  if (value.length < 8) return "Use at least 8 characters.";
  if (value.length > 128) return "Use at most 128 characters.";
  return undefined;
}
