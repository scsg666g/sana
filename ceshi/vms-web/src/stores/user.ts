import { defineStore } from "pinia";
import { login as apiLogin, logout as apiLogout, type LoginParams, type UserInfo } from "@/api/auth";

export const useUserStore = defineStore("user", {
  state: () => ({
    token: localStorage.getItem("vms_token") || "",
    userInfo: JSON.parse(localStorage.getItem("vms_user") || "null") as UserInfo | null
  }),
  actions: {
    async login(params: LoginParams) {
      const res: any = await apiLogin(params);
      const d = res.data;
      this.token = d.token;
      this.userInfo = d.userInfo;
      localStorage.setItem("vms_token", d.token);
      localStorage.setItem("vms_user", JSON.stringify(d.userInfo));
      return d;
    },
    async logout() {
      try { await apiLogout(); } catch {}
      this.token = "";
      this.userInfo = null;
      localStorage.removeItem("vms_token");
      localStorage.removeItem("vms_user");
    }
  }
});