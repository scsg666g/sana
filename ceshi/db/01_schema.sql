-- ============================================================
-- 车辆管理系统 VMS - Schema
-- 对齐《车辆管理系统开发文档.md》第 5 章
-- MySQL 8.0 / utf8mb4
-- ============================================================
SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

CREATE DATABASE IF NOT EXISTS `vms` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE `vms`;

-- ----------- 部门 -----------
CREATE TABLE IF NOT EXISTS `sys_dept` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `parent_id` BIGINT NOT NULL DEFAULT 0,
  `name` VARCHAR(50) NOT NULL,
  `sort` INT NOT NULL DEFAULT 0,
  `status` TINYINT NOT NULL DEFAULT 1,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `create_by` BIGINT NULL,
  `update_by` BIGINT NULL,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_dept_parent` (`parent_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='部门';

-- ----------- 用户 -----------
CREATE TABLE IF NOT EXISTS `sys_user` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `username` VARCHAR(50) NOT NULL,
  `password` VARCHAR(100) NOT NULL,
  `real_name` VARCHAR(50) NULL,
  `phone` VARCHAR(20) NULL,
  `email` VARCHAR(100) NULL,
  `dept_id` BIGINT NULL,
  `status` TINYINT NOT NULL DEFAULT 1 COMMENT '0停用 1启用',
  `last_login_time` DATETIME NULL,
  `last_login_ip` VARCHAR(50) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `create_by` BIGINT NULL,
  `update_by` BIGINT NULL,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_user_username` (`username`),
  KEY `idx_user_dept` (`dept_id`),
  KEY `idx_user_phone` (`phone`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户';

-- ----------- 角色 / 菜单 / 关联 -----------
CREATE TABLE IF NOT EXISTS `sys_role` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `code` VARCHAR(50) NOT NULL,
  `name` VARCHAR(50) NOT NULL,
  `remark` VARCHAR(255) NULL,
  `status` TINYINT NOT NULL DEFAULT 1,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_role_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色';

CREATE TABLE IF NOT EXISTS `sys_menu` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `parent_id` BIGINT NOT NULL DEFAULT 0,
  `name` VARCHAR(50) NOT NULL,
  `type` TINYINT NOT NULL COMMENT '1目录 2菜单 3按钮',
  `path` VARCHAR(200) NULL,
  `component` VARCHAR(200) NULL,
  `perm` VARCHAR(100) NULL,
  `icon` VARCHAR(50) NULL,
  `sort` INT NOT NULL DEFAULT 0,
  `visible` TINYINT NOT NULL DEFAULT 1,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_menu_parent` (`parent_id`),
  KEY `idx_menu_perm` (`perm`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='菜单';

CREATE TABLE IF NOT EXISTS `sys_user_role` (
  `user_id` BIGINT NOT NULL,
  `role_id` BIGINT NOT NULL,
  PRIMARY KEY (`user_id`,`role_id`),
  KEY `idx_ur_role` (`role_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户-角色';

CREATE TABLE IF NOT EXISTS `sys_role_menu` (
  `role_id` BIGINT NOT NULL,
  `menu_id` BIGINT NOT NULL,
  PRIMARY KEY (`role_id`,`menu_id`),
  KEY `idx_rm_menu` (`menu_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色-菜单';

-- ----------- 字典 -----------
CREATE TABLE IF NOT EXISTS `sys_dict` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `dict_type` VARCHAR(100) NOT NULL,
  `dict_name` VARCHAR(100) NOT NULL,
  `remark` VARCHAR(255) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_dict_type` (`dict_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='字典';

CREATE TABLE IF NOT EXISTS `sys_dict_item` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `dict_type` VARCHAR(100) NOT NULL,
  `item_label` VARCHAR(100) NOT NULL,
  `item_value` VARCHAR(100) NOT NULL,
  `sort` INT NOT NULL DEFAULT 0,
  `status` TINYINT NOT NULL DEFAULT 1,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_di_type` (`dict_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='字典项';

-- ----------- 附件 / 操作日志 -----------
CREATE TABLE IF NOT EXISTS `sys_file` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `original_name` VARCHAR(200) NOT NULL,
  `store_name` VARCHAR(200) NOT NULL,
  `path` VARCHAR(500) NOT NULL,
  `size` BIGINT NOT NULL DEFAULT 0,
  `mime` VARCHAR(100) NULL,
  `biz_type` VARCHAR(50) NULL,
  `biz_id` BIGINT NULL,
  `create_by` BIGINT NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_file_biz` (`biz_type`,`biz_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='附件';

CREATE TABLE IF NOT EXISTS `sys_oper_log` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `module` VARCHAR(50) NULL,
  `action` VARCHAR(50) NULL,
  `method` VARCHAR(10) NULL,
  `url` VARCHAR(255) NULL,
  `params` TEXT NULL,
  `result` TEXT NULL,
  `ip` VARCHAR(50) NULL,
  `user_id` BIGINT NULL,
  `username` VARCHAR(50) NULL,
  `cost_ms` INT NULL,
  `success` TINYINT NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_log_user` (`user_id`),
  KEY `idx_log_time` (`create_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='操作日志';

-- ============================================================
-- 业务表
-- ============================================================

-- ----------- 车辆 -----------
CREATE TABLE IF NOT EXISTS `vms_vehicle` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `plate_no` VARCHAR(20) NOT NULL,
  `vin` VARCHAR(30) NULL,
  `brand` VARCHAR(50) NULL,
  `model` VARCHAR(50) NULL,
  `color` VARCHAR(20) NULL,
  `seat_num` INT NULL,
  `vehicle_type` VARCHAR(20) NULL COMMENT '字典 vehicle_type',
  `purchase_date` DATE NULL,
  `purchase_price` DECIMAL(12,2) NULL,
  `insurance_expire` DATE NULL,
  `inspect_expire` DATE NULL,
  `status` TINYINT NOT NULL DEFAULT 1 COMMENT '1在用 2维修 3封存 4报废',
  `dept_id` BIGINT NULL,
  `driver_id` BIGINT NULL,
  `license_image` VARCHAR(500) NULL,
  `remark` VARCHAR(500) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `create_by` BIGINT NULL,
  `update_by` BIGINT NULL,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_vehicle_plate` (`plate_no`),
  KEY `idx_vehicle_status` (`status`),
  KEY `idx_vehicle_dept` (`dept_id`),
  KEY `idx_vehicle_driver` (`driver_id`),
  KEY `idx_vehicle_insurance_expire` (`insurance_expire`),
  KEY `idx_vehicle_inspect_expire` (`inspect_expire`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='车辆档案';

-- ----------- 驾驶员 -----------
CREATE TABLE IF NOT EXISTS `vms_driver` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `name` VARCHAR(50) NOT NULL,
  `emp_no` VARCHAR(50) NULL,
  `id_card` VARCHAR(50) NULL COMMENT '存储建议加密',
  `phone` VARCHAR(20) NULL,
  `license_no` VARCHAR(50) NULL,
  `license_type` VARCHAR(20) NULL COMMENT '准驾车型',
  `license_expire` DATE NULL,
  `hire_date` DATE NULL,
  `dept_id` BIGINT NULL,
  `status` TINYINT NOT NULL DEFAULT 1 COMMENT '1在职 2离职',
  `remark` VARCHAR(500) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_driver_emp_no` (`emp_no`),
  KEY `idx_driver_phone` (`phone`),
  KEY `idx_driver_license_expire` (`license_expire`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='驾驶员';

-- ----------- 用车申请 -----------
CREATE TABLE IF NOT EXISTS `vms_apply` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `apply_no` VARCHAR(32) NOT NULL,
  `apply_user_id` BIGINT NOT NULL,
  `dept_id` BIGINT NULL,
  `reason` VARCHAR(500) NULL,
  `start_time` DATETIME NOT NULL,
  `end_time` DATETIME NOT NULL,
  `from_addr` VARCHAR(200) NULL,
  `to_addr` VARCHAR(200) NULL,
  `estimate_km` DECIMAL(10,2) NULL,
  `passenger_num` INT NULL,
  `vehicle_type` VARCHAR(20) NULL,
  `status` TINYINT NOT NULL DEFAULT 0 COMMENT '0待审批 1审批中 2通过 3拒绝 4已派车 5出车中 6已完成 7已取消',
  `approver_id` BIGINT NULL,
  `approve_time` DATETIME NULL,
  `approve_remark` VARCHAR(500) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_apply_no` (`apply_no`),
  KEY `idx_apply_user` (`apply_user_id`),
  KEY `idx_apply_status` (`status`),
  KEY `idx_apply_start_time` (`start_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用车申请';

-- ----------- 派车单 -----------
CREATE TABLE IF NOT EXISTS `vms_dispatch` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `apply_id` BIGINT NOT NULL,
  `vehicle_id` BIGINT NOT NULL,
  `driver_id` BIGINT NULL,
  `actual_start_time` DATETIME NULL,
  `actual_end_time` DATETIME NULL,
  `start_km` DECIMAL(10,1) NULL,
  `end_km` DECIMAL(10,1) NULL,
  `status` TINYINT NOT NULL DEFAULT 0 COMMENT '0已派车 1出车中 2已完成 3已取消',
  `remark` VARCHAR(500) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_dispatch_apply` (`apply_id`),
  KEY `idx_dispatch_vehicle` (`vehicle_id`),
  KEY `idx_dispatch_driver` (`driver_id`),
  KEY `idx_dispatch_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='派车单';

-- ----------- 维修保养 -----------
CREATE TABLE IF NOT EXISTS `vms_maintenance` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `vehicle_id` BIGINT NOT NULL,
  `garage` VARCHAR(100) NULL,
  `in_time` DATETIME NULL,
  `out_time` DATETIME NULL,
  `fault_desc` VARCHAR(500) NULL,
  `items` VARCHAR(500) NULL,
  `part_fee` DECIMAL(12,2) NULL DEFAULT 0,
  `labor_fee` DECIMAL(12,2) NULL DEFAULT 0,
  `total_fee` DECIMAL(12,2) NULL DEFAULT 0,
  `attachment` VARCHAR(500) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_maint_vehicle` (`vehicle_id`),
  KEY `idx_maint_in_time` (`in_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='维修保养';

-- ----------- 加油 -----------
CREATE TABLE IF NOT EXISTS `vms_fuel` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `vehicle_id` BIGINT NOT NULL,
  `fuel_time` DATETIME NOT NULL,
  `fuel_type` VARCHAR(20) NULL,
  `price` DECIMAL(10,3) NULL,
  `liters` DECIMAL(10,2) NULL,
  `amount` DECIMAL(12,2) NULL,
  `odometer` DECIMAL(10,1) NULL,
  `station` VARCHAR(100) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_fuel_vehicle` (`vehicle_id`),
  KEY `idx_fuel_time` (`fuel_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='加油费用';

-- ----------- 违章 -----------
CREATE TABLE IF NOT EXISTS `vms_violation` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `vehicle_id` BIGINT NOT NULL,
  `driver_id` BIGINT NULL,
  `violate_time` DATETIME NULL,
  `location` VARCHAR(200) NULL,
  `behavior` VARCHAR(200) NULL,
  `score` INT NULL DEFAULT 0,
  `fine` DECIMAL(10,2) NULL DEFAULT 0,
  `status` TINYINT NOT NULL DEFAULT 0 COMMENT '0未处理 1已处理',
  `evidence` VARCHAR(500) NULL,
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `deleted` TINYINT NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  KEY `idx_viol_vehicle` (`vehicle_id`),
  KEY `idx_viol_driver` (`driver_id`),
  KEY `idx_viol_time` (`violate_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='违章';

SET FOREIGN_KEY_CHECKS = 1;