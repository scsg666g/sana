<template>
  <el-container class="h-screen">
    <el-aside width="220px" class="bg-[#001529]">
      <div class="logo">VMS 车辆管理</div>
      <el-menu :default-active="route.path" router background-color="#001529" text-color="#fff" active-text-color="#409EFF">
        <el-menu-item index="/dashboard"><el-icon><Odometer /></el-icon><span>仪表盘</span></el-menu-item>
        <el-menu-item index="/vehicle"><el-icon><Van /></el-icon><span>车辆档案</span></el-menu-item>
        <el-menu-item index="/driver"><el-icon><User /></el-icon><span>驾驶员</span></el-menu-item>
        <el-menu-item index="/apply"><el-icon><Document /></el-icon><span>用车申请</span></el-menu-item>
        <el-menu-item index="/dispatch"><el-icon><Position /></el-icon><span>派车调度</span></el-menu-item>
        <el-menu-item index="/maintenance"><el-icon><Tools /></el-icon><span>维修保养</span></el-menu-item>
        <el-menu-item index="/fuel"><el-icon><Coin /></el-icon><span>加油费用</span></el-menu-item>
        <el-menu-item index="/violation"><el-icon><Warning /></el-icon><span>违章管理</span></el-menu-item>
        <el-menu-item index="/report"><el-icon><DataAnalysis /></el-icon><span>报表统计</span></el-menu-item>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header class="flex items-center justify-between border-b">
        <div>{{ route.meta.title || "" }}</div>
        <el-dropdown @command="onCmd">
          <span class="cursor-pointer">{{ user.userInfo?.realName || user.userInfo?.username || "未登录" }} <el-icon><ArrowDown /></el-icon></span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </el-header>
      <el-main><router-view /></el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import { useRoute, useRouter } from "vue-router";
import { useUserStore } from "@/stores/user";
const route = useRoute();
const router = useRouter();
const user = useUserStore();
async function onCmd(cmd: string) {
  if (cmd === "logout") { await user.logout(); router.replace("/login"); }
}
</script>

<style scoped>
.h-screen { height: 100vh; }
.logo { color: #fff; text-align: center; padding: 16px 0; font-size: 18px; font-weight: 600; }
.el-header { background: #fff; }
.el-menu { border-right: none; }
.flex { display: flex; }
.items-center { align-items: center; }
.justify-between { justify-content: space-between; }
.cursor-pointer { cursor: pointer; }
.border-b { border-bottom: 1px solid #eee; }
</style>