package com.example.vms.module.dispatch;

import com.example.vms.common.response.PageVO;
import com.example.vms.common.response.R;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.web.bind.annotation.*;

@Tag(name = "派车单")
@RestController
@RequestMapping("/api/v1/dispatches")
public class DispatchController {
    private final DispatchService service;
    public DispatchController(DispatchService service) { this.service = service; }

    @Operation(summary = "分页")
    @GetMapping
    public R<PageVO<Dispatch>> page(@RequestParam(defaultValue = "1") long current,
                                 @RequestParam(defaultValue = "10") long size) {
        var p = service.page(current, size);
        return R.ok(new PageVO<>(p.getTotal(), p.getPages(), p.getCurrent(), p.getSize(), p.getRecords()));
    }

    @Operation(summary = "详情")
    @GetMapping("/{id}")
    public R<Dispatch> get(@PathVariable Long id) { return R.ok(service.get(id)); }

    @Operation(summary = "新增")
    @PostMapping
    public R<Long> create(@RequestBody Dispatch e) { return R.ok(service.create(e)); }

    @Operation(summary = "修改")
    @PutMapping("/{id}")
    public R<Boolean> update(@PathVariable Long id, @RequestBody Dispatch e) { e.setId(id); return R.ok(service.update(e)); }

    @Operation(summary = "删除")
    @DeleteMapping("/{id}")
    public R<Boolean> delete(@PathVariable Long id) { return R.ok(service.delete(id)); }
    @io.swagger.v3.oas.annotations.Operation(summary = "完结")
    @PostMapping("/{id}/finish")
    public R<Boolean> finish(@PathVariable Long id, @RequestParam(required=false) java.math.BigDecimal endKm) {
        Dispatch d = service.get(id);
        if (d == null) return R.fail(404, "not found");
        d.setStatus(2); d.setActualEndTime(java.time.LocalDateTime.now());
        if (endKm != null) d.setEndKm(endKm);
        return R.ok(service.update(d));
    }}