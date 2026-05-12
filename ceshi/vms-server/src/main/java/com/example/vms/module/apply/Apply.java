package com.example.vms.module.apply;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_apply")
public class Apply {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String applyNo;
    private Long applyUserId;
    private Long deptId;
    private String reason;
    private java.time.LocalDateTime startTime;
    private java.time.LocalDateTime endTime;
    private String fromAddr;
    private String toAddr;
    private java.math.BigDecimal estimateKm;
    private Integer passengerNum;
    private String vehicleType;
    private Integer status;
    private Long approverId;
    private java.time.LocalDateTime approveTime;
    private String approveRemark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}