package com.example.vms.module.maintenance;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_maintenance")
public class Maintenance {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long vehicleId;
    private String garage;
    private java.time.LocalDateTime inTime;
    private java.time.LocalDateTime outTime;
    private String faultDesc;
    private String items;
    private java.math.BigDecimal partFee;
    private java.math.BigDecimal laborFee;
    private java.math.BigDecimal totalFee;
    private String attachment;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}