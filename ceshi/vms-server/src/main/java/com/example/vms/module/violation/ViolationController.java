package com.example.vms.module.violation;

import com.example.vms.common.response.PageVO;
import com.example.vms.common.response.R;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.web.bind.annotation.*;

@Tag(name = "违章")
@RestController
@RequestMapping("/api/v1/violations")
public class ViolationController {
    private final ViolationService service;
    public ViolationController(ViolationService service) { this.service = service; }

    @Operation(summary = "分页")
    @GetMapping
    public R<PageVO<Violation>> page(@RequestParam(defaultValue = "1") long current,
                                 @RequestParam(defaultValue = "10") long size) {
        var p = service.page(current, size);
        return R.ok(new PageVO<>(p.getTotal(), p.getPages(), p.getCurrent(), p.getSize(), p.getRecords()));
    }

    @Operation(summary = "详情")
    @GetMapping("/{id}")
    public R<Violation> get(@PathVariable Long id) { return R.ok(service.get(id)); }

    @Operation(summary = "新增")
    @PostMapping
    public R<Long> create(@RequestBody Violation e) { return R.ok(service.create(e)); }

    @Operation(summary = "修改")
    @PutMapping("/{id}")
    public R<Boolean> update(@PathVariable Long id, @RequestBody Violation e) { e.setId(id); return R.ok(service.update(e)); }

    @Operation(summary = "删除")
    @DeleteMapping("/{id}")
    public R<Boolean> delete(@PathVariable Long id) { return R.ok(service.delete(id)); }
}