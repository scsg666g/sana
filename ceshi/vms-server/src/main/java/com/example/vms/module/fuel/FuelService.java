package com.example.vms.module.fuel;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class FuelService {
    private final FuelMapper mapper;
    public FuelService(FuelMapper mapper) { this.mapper = mapper; }

    public IPage<Fuel> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Fuel>().orderByDesc("id"));
    }
    public Fuel get(Long id) { return mapper.selectById(id); }
    public Long create(Fuel e) { mapper.insert(e); return e.getId(); }
    public boolean update(Fuel e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}