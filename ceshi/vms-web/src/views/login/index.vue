<template>
  <div class="login-wrap">
    <el-card class="login-card">
      <h2 style="text-align:center;margin:0 0 24px">车辆管理系统 VMS</h2>
      <el-form ref="formRef" :model="form" :rules="rules" @keyup.enter="submit">
        <el-form-item prop="username">
          <el-input v-model="form.username" placeholder="用户名" prefix-icon="User" />
        </el-form-item>
        <el-form-item prop="password">
          <el-input v-model="form.password" type="password" placeholder="密码" prefix-icon="Lock" show-password />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" style="width:100%" @click="submit">登录</el-button>
        </el-form-item>
      </el-form>
      <div style="color:#999;font-size:12px;text-align:center">默认 admin / 123456</div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, type FormInstance } from "element-plus";
import { useUserStore } from "@/stores/user";

const form = reactive({ username: "admin", password: "123456" });
const rules = {
  username: [{ required: true, message: "请输入用户名", trigger: "blur" }],
  password: [{ required: true, message: "请输入密码", trigger: "blur" }]
};
const formRef = ref<FormInstance>();
const loading = ref(false);
const router = useRouter();
const user = useUserStore();

async function submit() {
  if (!formRef.value) return;
  await formRef.value.validate(async (valid) => {
    if (!valid) return;
    loading.value = true;
    try {
      await user.login(form);
      ElMessage.success("登录成功");
      router.replace("/dashboard");
    } finally { loading.value = false; }
  });
}
</script>

<style scoped>
.login-wrap { height: 100vh; display: flex; align-items: center; justify-content: center; background: linear-gradient(135deg, #1d3557 0%, #457b9d 100%); }
.login-card { width: 380px; padding: 24px; }
</style>