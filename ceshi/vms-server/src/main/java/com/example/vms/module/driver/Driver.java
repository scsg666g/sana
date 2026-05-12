package com.example.vms.module.driver;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_driver")
public class Driver {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String name;
    private String empNo;
    private String idCard;
    private String phone;
    private String licenseNo;
    private String licenseType;
    private java.time.LocalDate licenseExpire;
    private java.time.LocalDate hireDate;
    private Long deptId;
    private Integer status;
    private String remark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}