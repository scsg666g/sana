USE `vms`;
SET NAMES utf8mb4;

-- 部门
INSERT IGNORE INTO `sys_dept`(id,parent_id,name,sort) VALUES
(1,0,'总公司',1),(2,1,'行政部',1),(3,1,'技术部',2),(4,1,'销售部',3);

-- 用户 admin / 123456 (BCrypt $2a)
INSERT IGNORE INTO `sys_user`(id,username,password,real_name,phone,email,dept_id,status) VALUES
(1,'admin','$2a$10$7JB720yubVSZvUI0rEqK/.VqGOZTH.ulu33dHOiBE8ByOhJIrdAu2','超级管理员','13800000000','admin@example.com',1,1);

-- 角色
INSERT IGNORE INTO `sys_role`(id,code,name,remark) VALUES
(1,'ADMIN','超级管理员','拥有所有权限'),
(2,'FLEET_MGR','车队管理员','管理车辆与驾驶员'),
(3,'DISPATCHER','调度员','负责派车'),
(4,'DRIVER','驾驶员','执行派车任务'),
(5,'USER','普通员工','发起用车申请');

INSERT IGNORE INTO `sys_user_role`(user_id,role_id) VALUES (1,1);

-- 菜单(节选)
INSERT IGNORE INTO `sys_menu`(id,parent_id,name,type,path,component,perm,icon,sort) VALUES
(100,0,'仪表盘',2,'/dashboard','dashboard/index',NULL,'Odometer',1),
(200,0,'车辆管理',1,'/vehicle',NULL,NULL,'Van',2),
(201,200,'车辆档案',2,'/vehicle/list','vehicle/index','vehicle:list',NULL,1),
(202,200,'新增车辆',3,NULL,NULL,'vehicle:add',NULL,2),
(203,200,'编辑车辆',3,NULL,NULL,'vehicle:edit',NULL,3),
(204,200,'删除车辆',3,NULL,NULL,'vehicle:delete',NULL,4),
(300,0,'驾驶员',2,'/driver','driver/index','driver:list','User',3),
(400,0,'用车申请',2,'/apply','apply/index','apply:list','Document',4),
(500,0,'派车调度',2,'/dispatch','dispatch/index','dispatch:list','Position',5),
(600,0,'维修保养',2,'/maintenance','maintenance/index','maintenance:list','Tools',6),
(700,0,'加油费用',2,'/fuel','fuel/index','fuel:list','Coin',7),
(800,0,'违章管理',2,'/violation','violation/index','violation:list','Warning',8),
(900,0,'报表统计',2,'/report','report/index','report:view','DataAnalysis',9);

-- 字典
INSERT IGNORE INTO `sys_dict`(id,dict_type,dict_name) VALUES
(1,'vehicle_type','车辆类型'),(2,'fuel_type','油品'),(3,'vehicle_status','车辆状态'),(4,'apply_status','申请状态');

INSERT IGNORE INTO `sys_dict_item`(dict_type,item_label,item_value,sort) VALUES
('vehicle_type','轿车','SEDAN',1),
('vehicle_type','SUV','SUV',2),
('vehicle_type','货车','TRUCK',3),
('vehicle_type','客车','BUS',4),
('fuel_type','92号汽油','92',1),
('fuel_type','95号汽油','95',2),
('fuel_type','0号柴油','DIESEL0',3),
('fuel_type','电','ELEC',4),
('vehicle_status','在用','1',1),
('vehicle_status','维修','2',2),
('vehicle_status','封存','3',3),
('vehicle_status','报废','4',4),
('apply_status','待审批','0',1),
('apply_status','审批中','1',2),
('apply_status','通过','2',3),
('apply_status','拒绝','3',4),
('apply_status','已派车','4',5),
('apply_status','出车中','5',6),
('apply_status','已完成','6',7),
('apply_status','已取消','7',8);

-- 示例车辆 & 驾驶员
INSERT IGNORE INTO `vms_vehicle`(id,plate_no,vin,brand,model,color,seat_num,vehicle_type,purchase_date,purchase_price,insurance_expire,inspect_expire,status,dept_id) VALUES
(1,'京A12345','LSVAU2180N123456','大众','帕萨特','黑',5,'SEDAN','2023-03-15',225000.00,'2027-03-14','2027-03-14',1,2),
(2,'京B66666','LFV2A21K8N123456','丰田','汉兰达','白',7,'SUV','2022-06-01',320000.00,'2026-05-31','2026-06-01',1,3);

INSERT IGNORE INTO `vms_driver`(id,name,emp_no,phone,license_no,license_type,license_expire,hire_date,status) VALUES
(1,'张师傅','D001','13900000001','110105199001011234','C1','2030-01-01','2022-01-01',1),
(2,'李师傅','D002','13900000002','110105198501011234','B2','2028-06-30','2021-05-01',1);