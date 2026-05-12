package com.example.vms.module.driver;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class DriverService {
    private final DriverMapper mapper;
    public DriverService(DriverMapper mapper) { this.mapper = mapper; }

    public IPage<Driver> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Driver>().orderByDesc("id"));
    }
    public Driver get(Long id) { return mapper.selectById(id); }
    public Long create(Driver e) { mapper.insert(e); return e.getId(); }
    public boolean update(Driver e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}