package com.example.vms.module.fuel;

import com.example.vms.common.response.PageVO;
import com.example.vms.common.response.R;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.web.bind.annotation.*;

@Tag(name = "加油费用")
@RestController
@RequestMapping("/api/v1/fuels")
public class FuelController {
    private final FuelService service;
    public FuelController(FuelService service) { this.service = service; }

    @Operation(summary = "分页")
    @GetMapping
    public R<PageVO<Fuel>> page(@RequestParam(defaultValue = "1") long current,
                                 @RequestParam(defaultValue = "10") long size) {
        var p = service.page(current, size);
        return R.ok(new PageVO<>(p.getTotal(), p.getPages(), p.getCurrent(), p.getSize(), p.getRecords()));
    }

    @Operation(summary = "详情")
    @GetMapping("/{id}")
    public R<Fuel> get(@PathVariable Long id) { return R.ok(service.get(id)); }

    @Operation(summary = "新增")
    @PostMapping
    public R<Long> create(@RequestBody Fuel e) { return R.ok(service.create(e)); }

    @Operation(summary = "修改")
    @PutMapping("/{id}")
    public R<Boolean> update(@PathVariable Long id, @RequestBody Fuel e) { e.setId(id); return R.ok(service.update(e)); }

    @Operation(summary = "删除")
    @DeleteMapping("/{id}")
    public R<Boolean> delete(@PathVariable Long id) { return R.ok(service.delete(id)); }
}