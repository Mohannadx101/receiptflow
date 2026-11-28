/**
 * Cognito user pool calls made directly over HTTPS (no SDK needed).
 * SignUp / ConfirmSignUp / InitiateAuth are public Cognito APIs that only need the app client id.
 */
import { config } from "./config";

interface Session {
  idToken: string;
  refreshToken: string;
  expiresAt: number;
  email: string;
}

const KEY = "receiptflow.session";

async function cognito<T>(action: string, body: object): Promise<T> {
  const { region } = config();
  const res = await fetch(`https://cognito-idp.${region}.amazonaws.com/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/x-amz-json-1.1",
      "X-Amz-Target": `AWSCognitoIdentityProviderService.${action}`,
    },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new AuthError(data.__type?.split("#").pop() ?? "Error", data.message ?? "Request failed");
  return data as T;
}

export class AuthError extends Error {
  constructor(public code: string, message: string) {
    super(message);
  }
}

export function friendlyAuthError(err: unknown): string {
  if (!(err instanceof AuthError)) return "Can't reach the sign-in service. Check your connection and try again.";
  switch (err.code) {
    case "NotAuthorizedException":
      return "Wrong email or password.";
    case "UserNotConfirmedException":
      return "Confirm your email first. Enter the code we sent you.";
    case "UsernameExistsException":
      return "An account with this email already exists. Sign in instead.";
    case "CodeMismatchException":
      return "That code doesn't match. Check the latest email and try again.";
    case "ExpiredCodeException":
      return "That code has expired. Send a new one.";
    case "InvalidPasswordException":
      return "Password needs at least 8 characters, including a lowercase letter and a number.";
    case "LimitExceededException":
    case "TooManyRequestsException":
      return "Too many attempts. Wait a minute and try again.";
    default:
      return err.message;
  }
}

export async function signUp(email: string, password: string) {
  await cognito("SignUp", {
    ClientId: config().userPoolClientId,
    Username: email,
    Password: password,
    UserAttributes: [{ Name: "email", Value: email }],
  });
}

export async function confirmSignUp(email: string, code: string) {
  await cognito("ConfirmSignUp", { ClientId: config().userPoolClientId, Username: email, ConfirmationCode: code });
}

export async function resendCode(email: string) {
  await cognito("ResendConfirmationCode", { ClientId: config().userPoolClientId, Username: email });
}

interface AuthResult {
  AuthenticationResult: { IdToken: string; RefreshToken?: string; ExpiresIn: number };
}

export async function signIn(email: string, password: string) {
  const r = await cognito<AuthResult>("InitiateAuth", {
    ClientId: config().userPoolClientId,
    AuthFlow: "USER_PASSWORD_AUTH",
    AuthParameters: { USERNAME: email, PASSWORD: password },
  });
  save({
    idToken: r.AuthenticationResult.IdToken,
    refreshToken: r.AuthenticationResult.RefreshToken ?? "",
    expiresAt: Date.now() + (r.AuthenticationResult.ExpiresIn - 60) * 1000,
    email,
  });
}

export function signOut() {
  localStorage.removeItem(KEY);
}

export function currentEmail(): string | null {
  return load()?.email ?? null;
}

/** A valid ID token, refreshing it with the refresh token when it has expired. */
export async function idToken(forceRefresh = false): Promise<string | null> {
  const s = load();
  if (!s) return null;
  if (!forceRefresh && s.expiresAt > Date.now()) return s.idToken;
  try {
    const r = await cognito<AuthResult>("InitiateAuth", {
      ClientId: config().userPoolClientId,
      AuthFlow: "REFRESH_TOKEN_AUTH",
      AuthParameters: { REFRESH_TOKEN: s.refreshToken },
    });
    save({ ...s, idToken: r.AuthenticationResult.IdToken, expiresAt: Date.now() + (r.AuthenticationResult.ExpiresIn - 60) * 1000 });
    return r.AuthenticationResult.IdToken;
  } catch {
    signOut();
    return null;
  }
}

function load(): Session | null {
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

function save(s: Session) {
  try {
    localStorage.setItem(KEY, JSON.stringify(s));
  } catch {
    /* private mode: session lasts for this tab only */
  }
}
