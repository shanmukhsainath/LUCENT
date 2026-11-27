const hasSession = Boolean(sessionStorage.getItem('meetmind_access_token'));
window.location.replace(hasSession ? 'dashboard/index.html' : 'login/index.html');
