import axios from "axios";

const baseURL = import.meta.env.VITE_API_BASE_URL || "/api/v1";

let inMemoryAccessToken: string | null = null;

export function setAccessToken(token: string | null) {
  inMemoryAccessToken = token;
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export const apiClient = axios.create({
  baseURL,
  withCredentials: true,
});

apiClient.interceptors.request.use((config) => {
  if (inMemoryAccessToken) {
    config.headers.Authorization = `Bearer ${inMemoryAccessToken}`;
  }
  return config;
});

let refreshPromise: Promise<string | null> | null = null;

/** Emitted when the API answers 403 because a temporary password must be changed. */
export const PASSWORD_CHANGE_REQUIRED_EVENT = "calibo:password-required";

apiClient.interceptors.response.use(
  (res) => res,
  async (error) => {
    const original = error.config;
    if (
      error.response?.status === 403 &&
      error.response?.data?.detail === "PASSWORD_CHANGE_REQUIRED"
    ) {
      window.dispatchEvent(new Event(PASSWORD_CHANGE_REQUIRED_EVENT));
      return Promise.reject(error);
    }
    if (
      error.response?.status === 401 &&
      !original?._retry &&
      !original?.url?.includes("/auth/login") &&
      !original?.url?.includes("/auth/refresh")
    ) {
      original._retry = true;
      if (!refreshPromise) {
        refreshPromise = axios
          .post(`${baseURL}/auth/refresh`, {}, { withCredentials: true })
          .then((r) => {
            const newToken = r.data?.access_token ?? null;
            setAccessToken(newToken);
            return newToken;
          })
          .catch(() => {
            setAccessToken(null);
            return null;
          })
          .finally(() => {
            refreshPromise = null;
          });
      }
      const token = await refreshPromise;
      if (token) {
        original.headers.Authorization = `Bearer ${token}`;
        return apiClient(original);
      }
    }
    return Promise.reject(error);
  }
);
