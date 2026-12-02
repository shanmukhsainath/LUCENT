let hasSession = false;
try {
  hasSession = Boolean(sessionStorage.getItem('meetmind_access_token'));
} catch {
  // Storage can be unavailable in strict privacy modes; the sign-in page remains usable.
}
window.location.replace(hasSession ? '/dashboard/index.html' : '/login/index.html');
