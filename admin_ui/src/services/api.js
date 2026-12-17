import axios from 'axios';
import toast from 'react-hot-toast';
import { apiErrorCode, extractApiErrorMessage } from '../utils/apiError';

// Create axios instance with cookie support
console.log('API URL:', import.meta.env.VITE_API_URL);
const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || 'https://aqua-element.uz/api/v1',
  timeout: 10000,
  withCredentials: true  // Enable sending cookies with requests
});

// CSRF token management
let csrfToken = null;

// Helper function to get cookie value by name
const getCookie = (name) => {
  const value = `; ${document.cookie}`;
  const parts = value.split(`; ${name}=`);
  if (parts.length === 2) return parts.pop().split(';').shift();
  return null;
};

// Function to get JWT CSRF token from cookie
const getJWTCSRFToken = () => {
  // Flask-JWT-Extended stores CSRF token in cookies with name 'csrf_access_token'
  return getCookie('csrf_access_token');
};

// Function to fetch CSRF token
const fetchCSRFToken = async () => {
  try {
    const response = await axios.get(
      `${import.meta.env.VITE_API_URL || 'https://aqua-element.uz/api/v1'}/csrf-token`,
      { withCredentials: true }
    );
    csrfToken = response.data.csrf_token;
    return csrfToken;
  } catch (error) {
    console.error('Failed to fetch CSRF token:', error);
    return null;
  }
};

// Initialize CSRF token on module load
fetchCSRFToken();

// Request interceptor to set headers
api.interceptors.request.use(
  async (config) => {
    // Add CSRF token for state-changing methods
    if (['post', 'put', 'patch', 'delete'].includes(config.method.toLowerCase())) {
      // First, try to get JWT CSRF token from cookie (for JWT-protected endpoints)
      let tokenToUse = getJWTCSRFToken();

      // If no JWT CSRF token, use the general CSRF token
      if (!tokenToUse) {
        if (!csrfToken) {
          await fetchCSRFToken();
        }
        tokenToUse = csrfToken;
      }

      // Add CSRF token to headers
      if (tokenToUse) {
        config.headers['X-CSRF-TOKEN'] = tokenToUse;
      }
    }

    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

// Response interceptor to handle errors
api.interceptors.response.use(
  (response) => {
    // Update CSRF token if provided in response headers
    const newCsrfToken = response.headers['x-csrftoken'];
    if (newCsrfToken) {
      csrfToken = newCsrfToken;
    }

    return response;
  },
  async (error) => {
    const message = extractApiErrorMessage(error, 'An error occurred');

    // Handle CSRF token errors (max 3 retries)
    if (error.response?.status === 400 &&
        (message.toLowerCase().includes('csrf') || error.response?.data?.error?.toLowerCase().includes('csrf'))) {
      const retryCount = error.config?.__csrfRetryCount || 0;
      if (retryCount < 3) {
        console.log(`CSRF token error, fetching new token... (attempt ${retryCount + 1}/3)`);
        await fetchCSRFToken();

        if (csrfToken && error.config) {
          error.config.__csrfRetryCount = retryCount + 1;
          error.config.headers['X-CSRF-TOKEN'] = csrfToken;
          return api.request(error.config);
        }
      }

      toast.error('Security token expired. Please refresh the page.');
      return Promise.reject(error);
    }

    // Handle JWT CSRF errors (422 status from Flask-JWT-Extended, max 3 retries)
    if (error.response?.status === 422 &&
        (message.toLowerCase().includes('csrf') || error.response?.data?.msg?.toLowerCase().includes('csrf'))) {
      const retryCount = error.config?.__csrfRetryCount || 0;
      if (retryCount < 3) {
        console.log(`JWT CSRF token error, retrying with token from cookie... (attempt ${retryCount + 1}/3)`);
        const jwtCsrfToken = getJWTCSRFToken();
        if (jwtCsrfToken && error.config) {
          error.config.__csrfRetryCount = retryCount + 1;
          error.config.headers['X-CSRF-TOKEN'] = jwtCsrfToken;
          return api.request(error.config);
        }
      }

      toast.error('Security token expired. Please refresh the page.');
      return Promise.reject(error);
    }

    if (error.response?.status === 401) {
      // Don't retry if this is the refresh endpoint itself
      const isRefreshEndpoint = error.config?.url?.includes('/auth/refresh-token');

      // Attempt token refresh before redirecting to login
      if (!isRefreshEndpoint && !error.config?.__isRetryAfterRefresh) {
        try {
          console.log('Access token expired, attempting refresh...');

          // Call refresh token endpoint directly (bypassing interceptor to avoid recursion)
          const refreshResponse = await api.post('/auth/refresh-token', {}, {
            withCredentials: true
          });

          if (refreshResponse.status === 200) {
            console.log('Token refreshed successfully, retrying original request...');

            // Retry the original request with new tokens (sent via cookies)
            error.config.__isRetryAfterRefresh = true;
            return api.request(error.config);
          }
        } catch (refreshError) {
          console.error('Token refresh failed:', refreshError);
          // Fall through to logout
        }
      }

      // If refresh failed, this is refresh endpoint, or already retried, logout.
      // UI-001: `admin_token` removal kept only to flush legacy values from
      // older builds; no new code writes it. HttpOnly cookies are cleared by
      // the /auth/logout response or will expire naturally on the server side.
      console.log('Logging out due to expired session');
      localStorage.removeItem('admin_token');
      localStorage.removeItem('admin_user');
      localStorage.removeItem('admin_permissions');
      window.location.href = '/login';
      toast.error('Session expired. Please login again.');
    } else if (error.config?.responseType === 'blob' || error.config?.callerShowsFailure) {
      // A blob caller owns its failure UI (a photo tile's "Photo unavailable", an export's own
      // message), and a Blob body leaves `message` as axios's bare "Request failed with status
      // code 404". One toast per request turned an outlet with 20 dead photos into 20 toasts.
      // After the 401 branch on purpose: a thumbnail still refreshes an expired session.
      // `callerShowsFailure` is the same for a JSON read: its caller says every failure in its place.
    } else if (error.config?.handledErrorCodes?.includes(apiErrorCode(error))) {
      // The request named this code as one its caller explains itself, in the
      // admin's language, so a toast here would show the same refusal twice.
      // Per request and per code: nothing is silenced for a request that names
      // no codes, and any other failure of this request still toasts below.
      // Ahead of the 403/5xx branches (spec §6.5): a self-decision or
      // self-approval refusal is a 403 its modal explains. Both envelopes:
      // `handle_api_exception` puts `error_code` at the top of the body, older
      // routes under `data`. The promise still rejects.
    } else if (error.response?.status === 403) {
      toast.error('Access denied. Insufficient permissions.');
    } else if (error.response?.status >= 500) {
      toast.error('Server error. Please try again later.');
    } else if (
      ['impact_confirmation_required', 'threshold_gap'].includes(apiErrorCode(error))
    ) {
      // Invariant: a response the caller resolves interactively (e.g. a confirm
      // dialog) must not also self-announce as a toast error. Scoped to these
      // two error_codes only — do not widen to all 409s/422s or all error_codes.
      // The promise still rejects below so each mutation's onError still runs.
    } else {
      toast.error(message);
    }

    return Promise.reject(error);
  }
);

// Export the API instance and CSRF token management
export { fetchCSRFToken, getCookie };
export default api;
