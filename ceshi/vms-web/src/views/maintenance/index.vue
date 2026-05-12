<template>
  <div>
    <el-card>
      <div style="margin-bottom:12px">
        <el-button type="primary" @click="openDialog()">新增</el-button>
        <el-button @click="loadData">刷新</el-button>
      </div>
      <el-table :data="list" v-loading="loading" border stripe>
        <el-table-column type="index" label="#" width="60" />
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column label="操作" width="180">
          <template #default="{ row }">
            <el-button size="small" @click="openDialog(row)">编辑</el-button>
            <el-popconfirm title="确认删除?" @confirm="remove(row.id)">
              <template #reference><el-button size="small" type="danger">删除</el-button></template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination style="margin-top:12px" v-model:current-page="page.current" v-model:page-size="page.size"
        :total="page.total" layout="total, prev, pager, next, sizes" @current-change="loadData" @size-change="loadData" />
    </el-card>

    <el-dialog v-model="dialogVisible" :title="editing?.id ? '编辑' : '新增'" width="600px">
      <el-form :model="editing" label-width="120px">
        <el-form-item label="备注(占位)">
          <el-input v-model="editing.remark" />
        </el-form-item>
        <el-alert type="info" :closable="false" title="该表单为占位,请按字段补全实际表单项" />
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref, onMounted } from "vue";
import { ElMessage } from "element-plus";
import { maintenanceApi } from "@/api/crud";

const list = ref<any[]>([]);
const loading = ref(false);
const page = reactive({ current: 1, size: 10, total: 0 });
const dialogVisible = ref(false);
const editing = ref<any>({});

async function loadData() {
  loading.value = true;
  try {
    const res: any = await maintenanceApi.page(page.current, page.size);
    list.value = res.data.records;
    page.total = res.data.total;
  } finally { loading.value = false; }
}

function openDialog(row?: any) {
  editing.value = row ? { ...row } : {};
  dialogVisible.value = true;
}

async function save() {
  if (editing.value.id) await maintenanceApi.update(editing.value.id, editing.value);
  else await maintenanceApi.create(editing.value);
  ElMessage.success("已保存");
  dialogVisible.value = false;
  loadData();
}

async function remove(id: number) {
  await maintenanceApi.remove(id);
  ElMessage.success("已删除");
  loadData();
}

onMounted(loadData);
</script>