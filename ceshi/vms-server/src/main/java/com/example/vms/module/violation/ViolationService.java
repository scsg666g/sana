package com.example.vms.module.violation;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class ViolationService {
    private final ViolationMapper mapper;
    public ViolationService(ViolationMapper mapper) { this.mapper = mapper; }

    public IPage<Violation> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Violation>().orderByDesc("id"));
    }
    public Violation get(Long id) { return mapper.selectById(id); }
    public Long create(Violation e) { mapper.insert(e); return e.getId(); }
    public boolean update(Violation e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}