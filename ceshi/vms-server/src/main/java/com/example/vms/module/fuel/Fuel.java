package com.example.vms.module.fuel;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_fuel")
public class Fuel {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long vehicleId;
    private java.time.LocalDateTime fuelTime;
    private String fuelType;
    private java.math.BigDecimal price;
    private java.math.BigDecimal liters;
    private java.math.BigDecimal amount;
    private java.math.BigDecimal odometer;
    private String station;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}