<template>
  <div>
    <el-row :gutter="16">
      <el-col :span="6"><el-card><div>车辆总数</div><div style="font-size:28px">--</div></el-card></el-col>
      <el-col :span="6"><el-card><div>在用驾驶员</div><div style="font-size:28px">--</div></el-card></el-col>
      <el-col :span="6"><el-card><div>本月用车申请</div><div style="font-size:28px">--</div></el-card></el-col>
      <el-col :span="6"><el-card><div>本月油费</div><div style="font-size:28px">--</div></el-card></el-col>
    </el-row>
    <el-alert style="margin-top:16px" title="这是占位仪表盘,可在 dashboard/index.vue 接入实际接口与 ECharts 图表" type="info" :closable="false" />
  </div>
</template>
<script setup lang="ts"></script>