package com.example.vms.module.report;

import com.example.vms.common.response.R;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

@Tag(name = "报表统计")
@RestController
@RequestMapping("/api/v1/reports")
public class ReportController {
    private final JdbcTemplate jdbc;
    public ReportController(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Operation(summary = "车辆使用率 TOP10(按派车单数)")
    @GetMapping("/usage")
    public R<List<Map<String, Object>>> usage() {
        String sql = "SELECT v.plate_no, v.brand, v.model, COUNT(d.id) AS trips " +
                "FROM vms_vehicle v LEFT JOIN vms_dispatch d ON d.vehicle_id = v.id AND d.deleted = 0 " +
                "WHERE v.deleted = 0 GROUP BY v.id ORDER BY trips DESC LIMIT 10";
        return R.ok(jdbc.queryForList(sql));
    }

    @Operation(summary = "月度油耗趋势(近12个月)")
    @GetMapping("/fuel-trend")
    public R<List<Map<String, Object>>> fuelTrend() {
        String sql = "SELECT DATE_FORMAT(fuel_time, '%Y-%m') AS ym, SUM(liters) AS liters, SUM(amount) AS amount " +
                "FROM vms_fuel WHERE deleted = 0 AND fuel_time >= DATE_SUB(CURDATE(), INTERVAL 12 MONTH) " +
                "GROUP BY ym ORDER BY ym";
        return R.ok(jdbc.queryForList(sql));
    }
}