package com.example.vms.module.dispatch;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_dispatch")
public class Dispatch {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long applyId;
    private Long vehicleId;
    private Long driverId;
    private java.time.LocalDateTime actualStartTime;
    private java.time.LocalDateTime actualEndTime;
    private java.math.BigDecimal startKm;
    private java.math.BigDecimal endKm;
    private Integer status;
    private String remark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}