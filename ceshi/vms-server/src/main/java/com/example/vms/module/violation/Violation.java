package com.example.vms.module.violation;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_violation")
public class Violation {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long vehicleId;
    private Long driverId;
    private java.time.LocalDateTime violateTime;
    private String location;
    private String behavior;
    private Integer score;
    private java.math.BigDecimal fine;
    private Integer status;
    private String evidence;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}