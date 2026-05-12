package com.example.vms.module.maintenance;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class MaintenanceService {
    private final MaintenanceMapper mapper;
    public MaintenanceService(MaintenanceMapper mapper) { this.mapper = mapper; }

    public IPage<Maintenance> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Maintenance>().orderByDesc("id"));
    }
    public Maintenance get(Long id) { return mapper.selectById(id); }
    public Long create(Maintenance e) { mapper.insert(e); return e.getId(); }
    public boolean update(Maintenance e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}