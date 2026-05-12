import request from "@/utils/request";

export interface PageResult<T> {
  total: number; pages: number; current: number; size: number; records: T[];
}

export function makeCrud<T = any>(base: string) {
  return {
    page: (current = 1, size = 10, extra: Record<string, any> = {}) =>
      request.get<any, { code: number; data: PageResult<T> }>(base, { params: { current, size, ...extra } }),
    get: (id: number | string) => request.get<any, { code: number; data: T }>(`${base}/${id}`),
    create: (data: Partial<T>) => request.post<any, { code: number; data: number }>(base, data),
    update: (id: number | string, data: Partial<T>) => request.put<any, { code: number; data: boolean }>(`${base}/${id}`, data),
    remove: (id: number | string) => request.delete<any, { code: number; data: boolean }>(`${base}/${id}`)
  };
}

export const vehicleApi = makeCrud("/v1/vehicles");
export const driverApi = makeCrud("/v1/drivers");
export const applyApi = makeCrud("/v1/applies");
export const dispatchApi = makeCrud("/v1/dispatches");
export const maintenanceApi = makeCrud("/v1/maintenances");
export const fuelApi = makeCrud("/v1/fuels");
export const violationApi = makeCrud("/v1/violations");
export const userApi = makeCrud("/v1/users");