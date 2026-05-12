package com.example.vms.module.vehicle;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableLogic;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;
import java.time.LocalDateTime;

@Data
@TableName("vms_vehicle")
public class Vehicle {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String plateNo;
    private String vin;
    private String brand;
    private String model;
    private String color;
    private Integer seatNum;
    private String vehicleType;
    private java.time.LocalDate purchaseDate;
    private java.math.BigDecimal purchasePrice;
    private java.time.LocalDate insuranceExpire;
    private java.time.LocalDate inspectExpire;
    private Integer status;
    private Long deptId;
    private Long driverId;
    private String licenseImage;
    private String remark;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
    @TableLogic
    private Integer deleted;
}