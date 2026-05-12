package com.example.vms.module.apply;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.springframework.stereotype.Service;

@Service
public class ApplyService {
    private final ApplyMapper mapper;
    public ApplyService(ApplyMapper mapper) { this.mapper = mapper; }

    public IPage<Apply> page(long current, long size) {
        return mapper.selectPage(new Page<>(current, size), new QueryWrapper<Apply>().orderByDesc("id"));
    }
    public Apply get(Long id) { return mapper.selectById(id); }
    public Long create(Apply e) { mapper.insert(e); return e.getId(); }
    public boolean update(Apply e) { return mapper.updateById(e) > 0; }
    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }
}