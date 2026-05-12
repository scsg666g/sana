package com.example.vms.module.vehicle;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.example.vms.common.response.R;
import io.swagger.v3.oas.annotations.Operation;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.List;

@RestController
@RequestMapping("/api/v1/vehicles")
public class VehicleRemindController {
    private final VehicleMapper mapper;
    public VehicleRemindController(VehicleMapper mapper) { this.mapper = mapper; }

    @Operation(summary = "到期提醒")
    @GetMapping("/expire-remind")
    public R<List<Vehicle>> expireRemind(@RequestParam(defaultValue = "30") int days) {
        LocalDate limit = LocalDate.now().plusDays(days);
        QueryWrapper<Vehicle> w = new QueryWrapper<>();
        w.le("insurance_expire", limit).or().le("inspect_expire", limit);
        return R.ok(mapper.selectList(w));
    }
}