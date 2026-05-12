import { createRouter, createWebHistory, type RouteRecordRaw } from "vue-router";

const routes: RouteRecordRaw[] = [
  { path: "/login", name: "Login", component: () => import("@/views/login/index.vue"), meta: { public: true } },
  {
    path: "/",
    component: () => import("@/layouts/MainLayout.vue"),
    redirect: "/dashboard",
    children: [
      { path: "dashboard", name: "Dashboard", component: () => import("@/views/dashboard/index.vue"), meta: { title: "仪表盘" } },
      { path: "vehicle", name: "Vehicle", component: () => import("@/views/vehicle/index.vue"), meta: { title: "车辆档案" } },
      { path: "driver", name: "Driver", component: () => import("@/views/driver/index.vue"), meta: { title: "驾驶员" } },
      { path: "apply", name: "Apply", component: () => import("@/views/apply/index.vue"), meta: { title: "用车申请" } },
      { path: "dispatch", name: "Dispatch", component: () => import("@/views/dispatch/index.vue"), meta: { title: "派车调度" } },
      { path: "maintenance", name: "Maintenance", component: () => import("@/views/maintenance/index.vue"), meta: { title: "维修保养" } },
      { path: "fuel", name: "Fuel", component: () => import("@/views/fuel/index.vue"), meta: { title: "加油费用" } },
      { path: "violation", name: "Violation", component: () => import("@/views/violation/index.vue"), meta: { title: "违章管理" } },
      { path: "report", name: "Report", component: () => import("@/views/report/index.vue"), meta: { title: "报表统计" } }
    ]
  },
  { path: "/:pathMatch(.*)*", redirect: "/dashboard" }
];

const router = createRouter({ history: createWebHistory(), routes });

router.beforeEach((to, _from, next) => {
  const token = localStorage.getItem("vms_token");
  if (!token && !to.meta.public) return next("/login");
  if (token && to.path === "/login") return next("/dashboard");
  next();
});

export default router;