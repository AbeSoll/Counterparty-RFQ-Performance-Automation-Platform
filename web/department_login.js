(function () {
  'use strict';

  const form = document.getElementById('departmentLoginForm');
  const fields = document.getElementById('loginFields');
  const username = document.getElementById('username');
  const password = document.getElementById('password');
  const submit = document.getElementById('signInButton');
  const error = document.getElementById('loginError');
  const togglePassword = document.getElementById('togglePassword');
  let pending = false;

  function showError(message, field) {
    error.textContent = message;
    if (field) field.setAttribute('aria-invalid', 'true');
    (field || error).focus();
  }

  function localRedirect(path) {
    if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//') || /[\\\u0000-\u001f\u007f]/.test(path)) return null;
    const target = new URL(path, window.location.origin);
    if (target.origin !== window.location.origin || target.pathname.startsWith('//')) return null;
    return target.pathname + target.search + target.hash;
  }

  togglePassword.addEventListener('click', function () {
    const visible = password.type === 'password';
    password.type = visible ? 'text' : 'password';
    togglePassword.textContent = visible ? 'Hide password' : 'Show password';
    togglePassword.setAttribute('aria-pressed', String(visible));
  });

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    if (pending) return;

    username.removeAttribute('aria-invalid');
    password.removeAttribute('aria-invalid');
    if (!username.value.trim()) {
      showError('Enter your username.', username);
      return;
    }
    if (!password.value) {
      showError('Enter your password.', password);
      return;
    }

    const body = new URLSearchParams({ username: username.value, password: password.value });
    const controller = new AbortController();
    const timeout = window.setTimeout(function () { controller.abort(); }, 30000);
    pending = true;
    fields.disabled = true;
    form.setAttribute('aria-busy', 'true');
    submit.textContent = 'Signing in…';

    try {
      const response = await fetch('/department/login', {
        method: 'POST',
        credentials: 'same-origin',
        mode: 'same-origin',
        redirect: 'error',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
        body: body,
        signal: controller.signal
      });
      const result = await response.json();
      if (!response.ok || !result || result.ok !== true) {
        const message = result && typeof result.error === 'string' && result.error.trim()
          ? result.error : 'Unable to sign in. Try again.';
        showError(message);
        return;
      }
      const destination = localRedirect(result.redirect);
      if (!destination) {
        showError('Unable to continue after sign-in. Try again.');
        return;
      }
      window.location.assign(destination);
    } catch (failure) {
      showError(failure.name === 'AbortError'
        ? 'Sign-in took too long. Try again.'
        : 'Unable to sign in. Try again.');
    } finally {
      window.clearTimeout(timeout);
      pending = false;
      fields.disabled = false;
      form.removeAttribute('aria-busy');
      submit.textContent = 'Sign in';
    }
  });
})();
