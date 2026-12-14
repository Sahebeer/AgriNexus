import axios from "axios";

const CONFIGURED_API_URL = process.env.NEXT_PUBLIC_API_URL?.trim().replace(/\/+$/, "");
const API_URL = CONFIGURED_API_URL || "http://localhost:8000";

const PRIVATE_LAN_HOST_RE =
  /^(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|[a-zA-Z0-9-]+\.local)$/;

export function resolveApiBaseUrl(): string {
  if (CONFIGURED_API_URL) {
    return CONFIGURED_API_URL;
  }
  if (typeof window !== "undefined") {
    const { protocol, hostname } = window.location;
    if (protocol === "http:" && hostname && PRIVATE_LAN_HOST_RE.test(hostname)) {
      return `http://${hostname}:8000`;
    }
  }
  return API_URL;
}

export const api = axios.create({
  baseURL: API_URL,
  timeout: 15000, // 15s default — increased from 8s to handle auth + data endpoints
  headers: {
    "Content-Type": "application/json",
  },
});

// Separate client for disease prediction — model loading takes 30-60s on first request
export const diseaseApi = axios.create({
  baseURL: API_URL,
  timeout: 120000, // 120s — ConvNeXt-Base (1GB) can take up to 60s to load on first call
  headers: {
    "Content-Type": "application/json",
  },
});

// Interceptor factory — applies to both api and diseaseApi
const applyInterceptors = (instance: ReturnType<typeof axios.create>) => {
  instance.interceptors.request.use(
    (config) => {
      if (typeof window !== "undefined") {
        config.baseURL = resolveApiBaseUrl();

        let token = null;
        try {
          token = localStorage.getItem("agrinexus_token");
        } catch (e) {
          console.warn("LocalStorage access restricted:", e);
        }

        if (token && config.headers) {
          config.headers.Authorization = `Bearer ${token}`;
        }
      }
      return config;
    },
    (error) => Promise.reject(error)
  );

  instance.interceptors.response.use(
    (response) => response,
    (error) => {
      if (error.response && error.response.status === 401) {
        if (typeof window !== "undefined") {
          localStorage.removeItem("agrinexus_token");
        }
      }
      return Promise.reject(error);
    }
  );
};

applyInterceptors(api);
applyInterceptors(diseaseApi);
export default api;
