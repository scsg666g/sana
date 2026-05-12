<template>
  <div>
    <el-card>
      <template #header>车辆使用率 TOP10</template>
      <el-table :data="usage" border stripe>
        <el-table-column prop="plate_no" label="车牌号" />
        <el-table-column prop="brand" label="品牌" />
        <el-table-column prop="model" label="型号" />
        <el-table-column prop="trips" label="派车次数" />
      </el-table>
    </el-card>
    <el-card style="margin-top:16px">
      <template #header>月度油耗趋势(近12个月)</template>
      <el-table :data="fuelTrend" border stripe>
        <el-table-column prop="ym" label="月份" />
        <el-table-column prop="liters" label="加油升数" />
        <el-table-column prop="amount" label="金额" />
      </el-table>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from "vue";
import request from "@/utils/request";
const usage = ref<any[]>([]);
const fuelTrend = ref<any[]>([]);
async function load() {
  const a: any = await request.get("/v1/reports/usage");
  usage.value = a.data || [];
  const b: any = await request.get("/v1/reports/fuel-trend");
  fuelTrend.value = b.data || [];
}
onMounted(load);
</script>