package com.example.vms.module.apply;

import com.example.vms.common.response.PageVO;
import com.example.vms.common.response.R;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import org.springframework.web.bind.annotation.*;

@Tag(name = "用车申请")
@RestController
@RequestMapping("/api/v1/applies")
public class ApplyController {
    private final ApplyService service;
    public ApplyController(ApplyService service) { this.service = service; }

    @Operation(summary = "分页")
    @GetMapping
    public R<PageVO<Apply>> page(@RequestParam(defaultValue = "1") long current,
                                 @RequestParam(defaultValue = "10") long size) {
        var p = service.page(current, size);
        return R.ok(new PageVO<>(p.getTotal(), p.getPages(), p.getCurrent(), p.getSize(), p.getRecords()));
    }

    @Operation(summary = "详情")
    @GetMapping("/{id}")
    public R<Apply> get(@PathVariable Long id) { return R.ok(service.get(id)); }

    @Operation(summary = "新增")
    @PostMapping
    public R<Long> create(@RequestBody Apply e) { return R.ok(service.create(e)); }

    @Operation(summary = "修改")
    @PutMapping("/{id}")
    public R<Boolean> update(@PathVariable Long id, @RequestBody Apply e) { e.setId(id); return R.ok(service.update(e)); }

    @Operation(summary = "删除")
    @DeleteMapping("/{id}")
    public R<Boolean> delete(@PathVariable Long id) { return R.ok(service.delete(id)); }
    @io.swagger.v3.oas.annotations.Operation(summary = "审批")
    @PostMapping("/{id}/approve")
    public R<Boolean> approve(@PathVariable Long id, @RequestParam Integer status, @RequestParam(required=false) String remark) {
        Apply a = service.get(id);
        if (a == null) return R.fail(404, "not found");
        a.setStatus(status); a.setApproveRemark(remark);
        a.setApproveTime(java.time.LocalDateTime.now());
        return R.ok(service.update(a));
    }}