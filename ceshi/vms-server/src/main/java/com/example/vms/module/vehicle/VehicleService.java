package com.example.vms.module.vehicle;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class VehicleService {
    private final VehicleMapper mapper;
    public VehicleService(VehicleMapper mapper) { this.mapper = mapper; }

    public IPage<Vehicle> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Vehicle>().orderByDesc("id"));
    }
    public Vehicle get(Long id) { return mapper.selectById(id); }
    public Long create(Vehicle e) { mapper.insert(e); return e.getId(); }
    public boolean update(Vehicle e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}