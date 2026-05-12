import axios, { type AxiosInstance } from "axios";
import { ElMessage } from "element-plus";
import router from "@/router";

const service: AxiosInstance = axios.create({
  baseURL: "/api",
  timeout: 15000
});

service.interceptors.request.use((cfg) => {
  const t = localStorage.getItem("vms_token");
  if (t) cfg.headers.Authorization = `Bearer ${t}`;
  return cfg;
});

service.interceptors.response.use(
  (res) => {
    const body = res.data;
    if (body && typeof body === "object" && "code" in body) {
      if (body.code === 200) return body;
      ElMessage.error(body.message || "请求失败");
      if (body.code === 401) {
        localStorage.removeItem("vms_token");
        router.replace("/login");
      }
      return Promise.reject(body);
    }
    return body;
  },
  (err) => {
    const status = err?.response?.status;
    if (status === 401) {
      localStorage.removeItem("vms_token");
      router.replace("/login");
    }
    ElMessage.error(err?.message || "网络错误");
    return Promise.reject(err);
  }
);

export default service;