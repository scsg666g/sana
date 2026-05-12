import request from "@/utils/request";

export interface LoginParams { username: string; password: string; captcha?: string; captchaKey?: string; }
export interface UserInfo { id: number; username: string; realName?: string; roles?: string[]; permissions?: string[]; }
export interface LoginResult { token: string; refreshToken?: string; expiresIn: number; userInfo: UserInfo; }

export const login = (data: LoginParams) =>
  request.post<any, { code: number; data: LoginResult }>("/v1/auth/login", data);

export const logout = () => request.post("/v1/auth/logout");